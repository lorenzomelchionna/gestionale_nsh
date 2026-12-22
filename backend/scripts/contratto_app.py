"""Il contratto fra il server e l'app installata sui telefoni.

Il sito si aggiorna insieme al server; un'app no. Se una rotta perde un campo,
i telefoni con la versione di prima si rompono e da qui non si vede. Perciò
`contratto/app.json` tiene la forma delle rotte che l'app usa, e
`tests/test_contratto_app.py` fallisce quando il codice se ne allontana.

    python scripts/contratto_app.py            # aggiorna il file
    python scripts/contratto_app.py --rompi    # anche con modifiche incompatibili

Senza `--rompi` si rifiuta di togliere qualcosa. Si usa quando nessuna
versione ancora ammessa (`APP_VERSIONE_MINIMA`) usa quella parte, e lascia
scritto nel file cosa si è rotto (`x-rotture`).

È uno schema OpenAPI valido: i tipi TypeScript dell'app nascono da lì, con
`npx openapi-typescript app.json -o api.d.ts`.
"""
import json
import os
import sys
from pathlib import Path

RADICE = Path(__file__).resolve().parent.parent
FILE = RADICE / "contratto" / "app.json"

# Le rotte che l'app chiama. Una schermata nuova che ne usa un'altra la
# aggiunge qui: da quel momento è protetta.
ROTTE: tuple[tuple[str, str], ...] = (
    ("get", "/api/app/status"),
    ("post", "/api/app/auth/login"),
    ("post", "/api/app/auth/refresh"),
    ("post", "/api/app/auth/logout"),
    ("get", "/api/app/me"),
    ("get", "/api/app/sessions"),
    ("delete", "/api/app/sessions/{session_id}"),
    ("put", "/api/app/push"),
    ("delete", "/api/app/push"),
    ("get", "/api/admin/team/{user_id}/app-sessions"),
    ("delete", "/api/admin/team/{user_id}/app-sessions/{session_id}"),
    # Agenda in lettura
    ("get", "/api/admin/appointments"),
    ("get", "/api/admin/appointments/{appointment_id}"),
    ("get", "/api/admin/collaborators"),
    ("get", "/api/admin/services"),
    ("get", "/api/admin/absences"),
    ("get", "/api/admin/extra-days"),
    ("get", "/api/admin/settings/chiusure"),
    # Richieste
    ("get", "/api/admin/appointments/pending"),
    ("post", "/api/admin/appointments/{appointment_id}/confirm"),
    ("post", "/api/admin/appointments/{appointment_id}/reject"),
    ("post", "/api/admin/appointments/{appointment_id}/reschedule"),
    ("put", "/api/admin/appointments/{appointment_id}"),
    ("get", "/api/admin/availability"),
    # Creare e annullare un appuntamento, con la cliente da cercare o da segnare
    ("post", "/api/admin/appointments"),
    ("post", "/api/admin/appointments/{appointment_id}/cancel"),
    ("get", "/api/admin/clients"),
    ("post", "/api/admin/clients"),
    # Scheda cliente
    ("get", "/api/admin/clients/{client_id}"),
    ("put", "/api/admin/clients/{client_id}"),
    ("get", "/api/admin/clients/{client_id}/appointments"),
    # Chiudere la visita
    ("post", "/api/admin/appointments/{appointment_id}/complete"),
    ("post", "/api/admin/appointments/{appointment_id}/checkout"),
    ("get", "/api/admin/products"),
    # Magazzino, e vendita a chi entra solo a comprare
    ("post", "/api/admin/products"),
    ("get", "/api/admin/products/{product_id}"),
    ("put", "/api/admin/products/{product_id}"),
    ("put", "/api/admin/products/{product_id}/image"),
    ("delete", "/api/admin/products/{product_id}/image"),
    ("post", "/api/admin/products/movements"),
    ("post", "/api/admin/payments"),
    # Listino
    ("put", "/api/admin/services/{service_id}"),
    # Collaboratori: assenze e giorni straordinari
    ("get", "/api/admin/absences/{collaborator_id}"),
    ("post", "/api/admin/absences"),
    ("delete", "/api/admin/absences/{absence_id}"),
    ("get", "/api/admin/extra-days/{collaborator_id}"),
    ("post", "/api/admin/extra-days"),
    ("delete", "/api/admin/extra-days/{extra_day_id}"),
    # Team: chi ha un accesso (i telefoni sono già qui sopra)
    ("get", "/api/admin/team"),
    # Riepilogo del giorno
    ("get", "/api/admin/dashboard/stats"),
    # Chat
    ("get", "/api/admin/chat/conversations"),
    ("get", "/api/admin/chat/conversations/{conversation_id}"),
    ("post", "/api/admin/chat/conversations/{conversation_id}/reply"),
    ("patch", "/api/admin/chat/conversations/{conversation_id}/archive"),
    ("put", "/api/admin/chat/conversations/{conversation_id}/client"),
    ("get", "/api/admin/chat/unread-count"),
    ("get", "/api/admin/chat/status"),
    ("get", "/api/admin/chat/messages/{message_id}/media/{index}"),
    # Clienti: le stesse rotte del portale
    ("get", "/api/public/services"),
    ("get", "/api/public/collaborators"),
    ("get", "/api/public/availability"),
    ("get", "/api/public/availability/calendar"),
    ("get", "/api/public/appointments"),
    ("post", "/api/public/appointments"),
    ("post", "/api/public/appointments/{appointment_id}/change"),
    ("post", "/api/public/appointments/{appointment_id}/cancel"),
    ("post", "/api/public/appointments/{appointment_id}/accept-alternative"),
    ("post", "/api/public/appointments/{appointment_id}/reject-alternative"),
    # Clienti: creare l'account. La sessione la apre poi `/api/app/auth/login`
    ("post", "/api/public/auth/register"),
    ("post", "/api/public/auth/verify-email"),
    ("post", "/api/public/auth/resend-code"),
    ("post", "/api/public/auth/verify-phone"),
    ("post", "/api/public/auth/resend-phone-code"),
    ("post", "/api/public/auth/change-phone"),
    ("post", "/api/public/auth/forgot-password"),
)

# ── Estrarre ──────────────────────────────────────────────────────────


def _senza_prosa(nodo):
    """Via titoli e descrizioni: riscrivere un commento non cambia il
    contratto. Solo se sono stringhe — un *campo* chiamato `description` è un
    dizionario, e resta."""
    if isinstance(nodo, dict):
        return {
            k: _senza_prosa(v) for k, v in nodo.items()
            if not (k in ("title", "description", "summary", "operationId") and isinstance(v, str))
        }
    if isinstance(nodo, list):
        return [_senza_prosa(v) for v in nodo]
    return nodo


def _riferimenti(nodo) -> set[str]:
    if isinstance(nodo, dict):
        trovati = {nodo["$ref"].rsplit("/", 1)[1]} if isinstance(nodo.get("$ref"), str) else set()
        return trovati.union(*(_riferimenti(v) for v in nodo.values()))
    if isinstance(nodo, list):
        return set().union(*(_riferimenti(v) for v in nodo))
    return set()


def estrai(schema: dict) -> dict:
    """Lo schema ridotto alle rotte dell'app, con i soli modelli che usano."""
    percorsi: dict = {}
    for metodo, percorso in ROTTE:
        operazione = schema["paths"].get(percorso, {}).get(metodo)
        if operazione is None:
            raise KeyError(f"rotta dell'app inesistente: {metodo.upper()} {percorso}")
        operazione = _senza_prosa(operazione)
        # Solo le risposte buone. Di un errore l'app guarda lo stato e `detail`.
        operazione["responses"] = {
            stato: {"description": "", **risposta}
            for stato, risposta in operazione["responses"].items() if stato.startswith("2")
        }
        operazione.pop("tags", None)
        operazione.pop("security", None)
        percorsi.setdefault(percorso, {})[metodo] = operazione

    modelli = schema.get("components", {}).get("schemas", {})
    usati: set[str] = set()
    da_vedere = _riferimenti(percorsi)
    while da_vedere:
        nome = da_vedere.pop()
        if nome not in usati:
            usati.add(nome)
            da_vedere |= _riferimenti(modelli[nome])
    return {
        "openapi": schema["openapi"],
        "info": {"title": "New Style Hair – app", "version": "1"},
        "paths": percorsi,
        "components": {"schemas": {n: _senza_prosa(modelli[n]) for n in sorted(usati)}},
    }


def attuale() -> dict:
    from app.main import app
    # La matrice dei permessi sa già leggere il livello di ogni rotta.
    from tests.test_permissions_matrix import actual_guards

    contratto = {**estrai(app.openapi()), "x-rotture": []}
    livelli = actual_guards()
    for metodo, percorso in ROTTE:
        contratto["paths"][percorso][metodo]["x-permesso"] = livelli[(metodo.upper(), percorso)]
    return contratto


# ── Confrontare ───────────────────────────────────────────────────────

TETTI = ("maxLength", "maximum", "exclusiveMaximum", "maxItems")
PAVIMENTI = ("minLength", "minimum", "exclusiveMinimum", "minItems")
# Le parole che il confronto sa leggere. Una che non è qui ed è cambiata conta
# come rottura: meglio un falso allarme che un telefono rotto in silenzio.
CONOSCIUTE = {
    "_nome", "type", "format", "enum", "const", "properties", "required", "items",
    "additionalProperties", "default", "pattern", "discriminator", "examples",
    *TETTI, *PAVIMENTI,
}
# Chi passava deve poter passare ancora.
PERMESSI_PIU_LARGHI = {"public": set(), "staff": {"public"}, "admin": {"staff", "public"},
                       "client": {"public"}, "app": {"public"}}


class _Confronto:
    """Cosa, nello schema nuovo, romperebbe un'app scritta su quello vecchio.

    Il verso conta. In una **risposta** il server può dare di più, mai di
    meno. In una **richiesta** può accettare di più, mai pretendere di più.
    """

    def __init__(self, vecchio: dict, nuovo: dict):
        self.vecchio, self.nuovo = vecchio, nuovo
        self.rotture: list[str] = []

    def esegui(self) -> list[str]:
        for percorso, metodi in self.vecchio["paths"].items():
            for metodo, prima in metodi.items():
                dove = f"{metodo.upper()} {percorso}"
                dopo = self.nuovo["paths"].get(percorso, {}).get(metodo)
                if dopo is None:
                    self.rotture.append(f"{dove}: rotta sparita")
                    continue
                da, a = prima.get("x-permesso"), dopo.get("x-permesso")
                if da != a and a not in PERMESSI_PIU_LARGHI.get(da, set()):
                    self.rotture.append(f"{dove}: permesso da {da} a {a}")
                self.rotture += self._parametri(dove, prima, dopo)
                self.rotture += self._corpo(dove, prima, dopo)
                self.rotture += self._risposte(dove, prima, dopo)
        return self.rotture

    def _parametri(self, dove, prima, dopo):
        def per_nome(op):
            return {(p["in"], p["name"]): p for p in op.get("parameters", [])}
        vecchi, nuovi = per_nome(prima), per_nome(dopo)
        for chiave, p in vecchi.items():
            if chiave not in nuovi:
                yield f"{dove}: parametro «{chiave[1]}» sparito"
            else:
                yield from self._schema(
                    p.get("schema", {}), nuovi[chiave].get("schema", {}),
                    "richiesta", f"{dove} ?{chiave[1]}", (),
                )
        for chiave, p in nuovi.items():
            if p.get("required") and not vecchi.get(chiave, {}).get("required"):
                yield f"{dove}: parametro «{chiave[1]}» ora obbligatorio"

    def _corpo(self, dove, prima, dopo):
        vecchio, nuovo = prima.get("requestBody"), dopo.get("requestBody")
        if nuovo and nuovo.get("required") and not (vecchio or {}).get("required"):
            yield f"{dove}: ora serve un corpo"
        if vecchio:
            yield from self._contenuti(vecchio, nuovo or {}, "richiesta", dove)

    def _risposte(self, dove, prima, dopo):
        for stato, risposta in prima["responses"].items():
            if stato not in dopo["responses"]:
                yield f"{dove}: non risponde più {stato}"
            else:
                yield from self._contenuti(
                    risposta, dopo["responses"][stato], "risposta", f"{dove} →"
                )

    def _contenuti(self, vecchio, nuovo, verso, dove):
        for tipo, contenuto in vecchio.get("content", {}).items():
            altro = nuovo.get("content", {}).get(tipo)
            if altro is None:
                yield f"{dove}: {verso} senza più {tipo}"
            else:
                yield from self._schema(
                    contenuto.get("schema", {}), altro.get("schema", {}), verso, dove, ()
                )

    @staticmethod
    def _varianti(schema: dict, documento: dict) -> list[dict]:
        """Le forme possibili, coi riferimenti sciolti: `Optional[X]` sono due."""
        if "$ref" in schema:
            nome = schema["$ref"].rsplit("/", 1)[1]
            return [
                {"_nome": nome, **v} if "_nome" not in v else v
                for v in _Confronto._varianti(documento["components"]["schemas"][nome], documento)
            ]
        for chiave in ("anyOf", "oneOf"):
            if chiave in schema:
                return [v for s in schema[chiave] for v in _Confronto._varianti(s, documento)]
        if len(schema.get("allOf", [])) == 1:
            return _Confronto._varianti(schema["allOf"][0], documento)
        return [schema]

    def _schema(self, vecchio, nuovo, verso, dove, visti) -> list[str]:
        prima = self._varianti(vecchio, self.vecchio)
        dopo = self._varianti(nuovo, self.nuovo)
        # Risposta: ogni forma che il server può dare, l'app la conosceva già.
        # Richiesta: ogni forma che l'app può mandare, il server la accetta.
        da_coprire, disponibili = (dopo, prima) if verso == "risposta" else (prima, dopo)
        rotture: list[str] = []
        for forma in da_coprire:
            tentativi = [
                self._forma(*((a, forma) if verso == "risposta" else (forma, a)), verso, dove, visti)
                for a in disponibili
            ]
            if all(tentativi):
                # Si racconta il tentativo andato meno peggio: con `Optional`
                # l'altro direbbe solo «era null».
                rotture += min(tentativi, key=lambda t: (t[0].endswith("tipo diverso"), len(t)))
        return rotture

    def _forma(self, prima, dopo, verso, dove, visti) -> list[str]:
        coppia = (prima.get("_nome"), dopo.get("_nome"))
        if all(coppia):
            if coppia in visti:
                return []
            visti = (*visti, coppia)
        # Senza tipo vuol dire «qualsiasi cosa»: in una richiesta va bene tutto.
        if (prima.get("type"), prima.get("format")) != (dopo.get("type"), dopo.get("format")):
            return [f"{dove}: tipo diverso"]

        rotture: list[str] = []
        for chiave in sorted((prima.keys() | dopo.keys()) - CONOSCIUTE):
            if prima.get(chiave) != dopo.get(chiave):
                rotture.append(f"{dove}: «{chiave}» cambiato, non so confrontarlo")
        # L'app che non manda un valore conta su quello che c'era.
        if verso == "richiesta" and prima.get("default") != dopo.get("default"):
            rotture.append(f"{dove}: valore predefinito diverso")
        rotture += self._altri_campi(prima, dopo, verso, dove, visti)
        valori_prima, valori_dopo = self._valori(prima), self._valori(dopo)
        if verso == "risposta" and valori_prima is not None:
            if valori_dopo is None or valori_dopo - valori_prima:
                rotture.append(f"{dove}: può dare valori che l'app non conosce")
        if verso == "richiesta" and valori_dopo is not None:
            if valori_prima is None or valori_prima - valori_dopo:
                rotture.append(f"{dove}: non accetta più alcuni valori")
        if verso == "richiesta":
            rotture += self._limiti(prima, dopo, dove)

        campi_prima, campi_dopo = prima.get("properties", {}), dopo.get("properties", {})
        servono_prima, servono_dopo = set(prima.get("required", [])), set(dopo.get("required", []))
        for nome, schema in campi_prima.items():
            if nome not in campi_dopo:
                rotture.append(f"{dove}: campo «{nome}» sparito")
                continue
            if verso == "risposta" and nome in servono_prima and nome not in servono_dopo:
                rotture.append(f"{dove}: campo «{nome}» non è più garantito")
            rotture += self._schema(schema, campi_dopo[nome], verso, f"{dove}.{nome}", visti)
        if verso == "richiesta":
            for nome in sorted(servono_dopo - servono_prima):
                rotture.append(f"{dove}: campo «{nome}» ora obbligatorio")
        if "items" in prima or "items" in dopo:
            rotture += self._schema(
                prima.get("items", {}), dopo.get("items", {}), verso, f"{dove}[]", visti
            )
        return rotture

    def _altri_campi(self, prima, dopo, verso, dove, visti) -> list[str]:
        """`additionalProperties`: assente e `true` dicono la stessa cosa."""
        a = prima.get("additionalProperties", True)
        b = dopo.get("additionalProperties", True)
        if a == b or (verso == "risposta" and b is False) or (verso == "richiesta" and b is True):
            return []
        if isinstance(a, dict) and isinstance(b, dict):
            return self._schema(a, b, verso, f"{dove}{{}}", visti)
        # Da chiuso ad aperto in una risposta sono solo campi in più.
        if verso == "risposta" and a is False:
            return []
        return [f"{dove}: campi liberi trattati diversamente"]

    @staticmethod
    def _valori(schema):
        if "const" in schema:
            return {schema["const"]}
        return set(schema["enum"]) if "enum" in schema else None

    @staticmethod
    def _limiti(prima, dopo, dove):
        for chiave in TETTI:
            if chiave in dopo and (chiave not in prima or dopo[chiave] < prima[chiave]):
                yield f"{dove}: {chiave} più stretto"
        for chiave in PAVIMENTI:
            if chiave in dopo and (chiave not in prima or dopo[chiave] > prima[chiave]):
                yield f"{dove}: {chiave} più stretto"
        if "pattern" in dopo and dopo["pattern"] != prima.get("pattern"):
            yield f"{dove}: formato diverso"


def rotture(vecchio: dict, nuovo: dict) -> list[str]:
    return _Confronto(vecchio, nuovo).esegui()


def in_testo(contratto: dict) -> str:
    return json.dumps(contratto, indent=1, ensure_ascii=False, sort_keys=True) + "\n"


def main() -> int:
    nuovo = attuale()
    if FILE.exists():
        vecchio = json.loads(FILE.read_text())
        nuovo["x-rotture"] = vecchio.get("x-rotture", [])
        rotte = rotture(vecchio, nuovo)
        if rotte:
            print("Le app già installate si romperebbero:")
            print("\n".join(f"  - {r}" for r in rotte))
            if "--rompi" not in sys.argv:
                print("Aggiungi invece di togliere, oppure --rompi se nessuna versione ammessa lo usa.")
                return 1
            nuovo["x-rotture"] = [*nuovo["x-rotture"], *rotte]
    FILE.parent.mkdir(exist_ok=True)
    FILE.write_text(in_testo(nuovo))
    print(f"Scritto {FILE.relative_to(RADICE)}")
    return 0


if __name__ == "__main__":
    os.environ.setdefault("APP_ENV", "development")
    sys.path.insert(0, str(RADICE))
    sys.exit(main())
