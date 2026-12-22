"""
Permission matrix.

This is the coherence guard: EXPECTED_GUARDS pins the auth level of every route
in the app. Adding, removing or re-guarding a route makes this fail until the
map is updated deliberately — so an endpoint can never quietly ship without an
auth decision, which is how the escalation bug reached production.

Guard levels:
  admin  → Depends(require_admin)       staff with role=admin only
  staff  → Depends(get_current_user)    admin or collaborator
  client → Depends(get_current_client)  portal account
  app    → Depends(get_persona_app)     staff or client, with an open app session
  public → no authentication
"""
import pytest
from fastapi.routing import APIRoute

from app.dependencies import (
    get_current_client, get_current_user, get_persona_app, require_admin,
)
from app.main import app
from tests.conftest import auth

GUARD_BY_DEPENDENCY = {
    require_admin: "admin",
    get_current_user: "staff",
    get_current_client: "client",
    get_persona_app: "app",
}

EXPECTED_GUARDS = {
    ("POST", "/api/admin/absences"): "admin",
    ("DELETE", "/api/admin/absences/{absence_id}"): "admin",
    ("GET", "/api/admin/absences/{collaborator_id}"): "staff",
    ("GET", "/api/admin/absences"): "staff",
    ("GET", "/api/admin/appointments"): "staff",
    ("POST", "/api/admin/appointments"): "staff",
    ("GET", "/api/admin/appointments/pending"): "staff",
    ("GET", "/api/admin/appointments/export"): "admin",
    ("DELETE", "/api/admin/appointments/{appointment_id}"): "staff",
    ("GET", "/api/admin/appointments/{appointment_id}"): "staff",
    ("PUT", "/api/admin/appointments/{appointment_id}"): "staff",
    ("POST", "/api/admin/appointments/{appointment_id}/cancel"): "staff",
    ("POST", "/api/admin/appointments/{appointment_id}/complete"): "staff",
    # Incassare è cassa: solo admin, come `POST /api/admin/payments`.
    ("POST", "/api/admin/appointments/{appointment_id}/checkout"): "admin",
    ("POST", "/api/admin/appointments/{appointment_id}/confirm"): "staff",
    ("POST", "/api/admin/appointments/{appointment_id}/reject"): "staff",
    ("POST", "/api/admin/appointments/{appointment_id}/reschedule"): "staff",
    # The shared sign-in screen. Public by necessity — it is where a session
    # begins — and it may return either a staff or a client token, so what it
    # hands out matters more than what guards it. See tests/test_unified_login.
    ("POST", "/api/auth/login"): "public",
    ("POST", "/api/admin/auth/login"): "public",
    ("GET", "/api/admin/auth/me"): "staff",
    ("POST", "/api/admin/auth/refresh"): "public",
    ("GET", "/api/admin/availability"): "staff",
    # Chat: staff, not admin-only — answering clients is day-to-day work for
    # collaborators too, and the inbox exposes no financial data.
    ("GET", "/api/admin/chat/conversations"): "staff",
    ("GET", "/api/admin/chat/conversations/{conversation_id}"): "staff",
    ("POST", "/api/admin/chat/conversations/{conversation_id}/reply"): "staff",
    ("PATCH", "/api/admin/chat/conversations/{conversation_id}/archive"): "staff",
    ("PUT", "/api/admin/chat/conversations/{conversation_id}/client"): "staff",
    # Cancellare non si annulla: solo admin, mentre archiviare resta a tutto lo staff.
    ("DELETE", "/api/admin/chat/conversations/{conversation_id}"): "admin",
    ("GET", "/api/admin/chat/unread-count"): "staff",
    ("GET", "/api/admin/chat/status"): "staff",
    ("GET", "/api/admin/chat/messages/{message_id}/media/{index}"): "staff",
    ("GET", "/api/admin/clients"): "staff",
    ("POST", "/api/admin/clients"): "admin",
    ("DELETE", "/api/admin/clients/{client_id}"): "admin",
    ("GET", "/api/admin/clients/{client_id}"): "staff",
    # Schede eliminate: solo admin, come eliminare.
    ("GET", "/api/admin/clients/deleted"): "admin",
    ("POST", "/api/admin/clients/{client_id}/restore"): "admin",
    ("PUT", "/api/admin/clients/{client_id}"): "admin",
    ("GET", "/api/admin/clients/{client_id}/appointments"): "staff",
    # Unione schede: admin, come `POST /api/admin/clients`. Sposta appuntamenti,
    # incassi e buoni regalo fra due persone e non si annulla — non è la stessa
    # cosa di leggere l'anagrafica, che è staff. L'anteprima è admin anche lei:
    # mostra quanti incassi ha una cliente, cioè dati che il resto della cassa
    # non fa vedere ai collaboratori.
    ("GET", "/api/admin/clients/{client_id}/merge-preview"): "admin",
    ("POST", "/api/admin/clients/{client_id}/merge"): "admin",
    ("POST", "/api/admin/clients/{client_id}/reset-password"): "admin",
    ("POST", "/api/admin/clients/{client_id}/portal-account"): "admin",
    ("GET", "/api/admin/collaborators"): "staff",
    ("POST", "/api/admin/collaborators"): "admin",
    ("PUT", "/api/admin/collaborators/order"): "admin",
    ("DELETE", "/api/admin/collaborators/{collaborator_id}"): "admin",
    ("GET", "/api/admin/collaborators/{collaborator_id}"): "staff",
    ("PUT", "/api/admin/collaborators/{collaborator_id}"): "admin",
    ("PUT", "/api/admin/collaborators/{collaborator_id}/schedule"): "admin",
    ("PUT", "/api/admin/collaborators/{collaborator_id}/services"): "admin",
    ("GET", "/api/admin/dashboard/revenue-chart"): "admin",
    ("GET", "/api/admin/dashboard/stats"): "admin",
    ("GET", "/api/admin/dashboard/yearly-chart"): "admin",
    ("GET", "/api/admin/expenses"): "admin",
    ("POST", "/api/admin/expenses"): "admin",
    ("DELETE", "/api/admin/expenses/{expense_id}"): "admin",
    ("PUT", "/api/admin/expenses/{expense_id}"): "admin",
    ("POST", "/api/admin/extra-days"): "admin",
    ("GET", "/api/admin/extra-days/{collaborator_id}"): "admin",
    # Per intervallo, per la griglia del calendario: staff, come il
    # calendario stesso e come l'analoga rotta delle assenze.
    ("GET", "/api/admin/extra-days"): "staff",
    # Buoni regalo: admin, come tutta la cassa. Un buono è denaro al
    # portatore — chi lo emette decide un incasso, chi lo riscatta decide che
    # un servizio è pagato, e chi lo annulla cancella un credito di qualcuno.
    # Anche la sola lettura resta admin: `payments` lo è già, e il registro
    # dei buoni dice quanto il salone ha incassato e quanto deve ancora.
    ("GET", "/api/admin/gift-cards"): "admin",
    ("POST", "/api/admin/gift-cards"): "admin",
    ("GET", "/api/admin/gift-cards/by-code/{code}"): "admin",
    ("POST", "/api/admin/gift-cards/{gift_card_id}/cancel"): "admin",
    ("POST", "/api/admin/gift-cards/{gift_card_id}/redeem"): "admin",
    ("POST", "/api/admin/gift-cards/{gift_card_id}/redemptions/{redemption_id}/reverse"): "admin",
    ("POST", "/api/admin/gift-cards/{gift_card_id}/resend-email"): "admin",
    ("DELETE", "/api/admin/extra-days/{extra_day_id}"): "admin",
    ("POST", "/api/admin/messaging/preview"): "admin",
    ("POST", "/api/admin/messaging/send"): "admin",
    ("GET", "/api/admin/messaging/invii"): "admin",
    ("GET", "/api/admin/payments"): "admin",
    ("POST", "/api/admin/payments"): "admin",
    ("POST", "/api/admin/payments/{payment_id}/reverse"): "admin",
    ("GET", "/api/admin/products"): "staff",
    ("POST", "/api/admin/products"): "admin",
    ("POST", "/api/admin/products/movements"): "admin",
    ("GET", "/api/admin/products/{product_id}"): "staff",
    ("PUT", "/api/admin/products/{product_id}"): "admin",
    ("PUT", "/api/admin/products/{product_id}/image"): "admin",
    ("DELETE", "/api/admin/products/{product_id}/image"): "admin",
    ("GET", "/api/admin/services"): "staff",
    ("POST", "/api/admin/services"): "admin",
    ("DELETE", "/api/admin/services/{service_id}"): "admin",
    ("GET", "/api/admin/services/{service_id}"): "staff",
    ("PUT", "/api/admin/services/{service_id}"): "admin",
    # Team: admin-only, except changing your own password which any staff does.
    ("GET", "/api/admin/team"): "admin",
    # Registro dei messaggi: numeri, indirizzi e testi di tutte le clienti.
    ("GET", "/api/admin/registro-messaggi"): "admin",
    ("GET", "/api/admin/registro-messaggi/tipi"): "admin",
    ("POST", "/api/admin/team"): "admin",
    ("PUT", "/api/admin/team/{user_id}"): "admin",
    ("POST", "/api/admin/team/{user_id}/reset-password"): "admin",
    ("POST", "/api/admin/team/me/password"): "staff",
    ("GET", "/api/admin/settings/booking"): "admin",
    ("PUT", "/api/admin/settings/booking"): "admin",
    # Solo i giorni di chiusura, per il calendario del collaboratore (2026-12-07).
    ("GET", "/api/admin/settings/chiusure"): "staff",
    ("GET", "/api/admin/waitlist"): "admin",
    ("POST", "/api/admin/waitlist"): "admin",
    ("DELETE", "/api/admin/waitlist/{entry_id}"): "admin",
    ("PATCH", "/api/admin/waitlist/{entry_id}/fulfil"): "admin",
    ("POST", "/api/admin/waitlist/{entry_id}/notify"): "admin",
    ("GET", "/api/public/calendario/{appointment_id}/appuntamento.ics"): "public",
    ("GET", "/api/public/appointments"): "client",
    ("POST", "/api/public/appointments"): "client",
    ("POST", "/api/public/appointments/{appointment_id}/accept-alternative"): "client",
    ("POST", "/api/public/appointments/{appointment_id}/cancel"): "client",
    ("POST", "/api/public/appointments/{appointment_id}/change"): "client",
    ("POST", "/api/public/appointments/{appointment_id}/reject-alternative"): "client",
    ("POST", "/api/public/auth/forgot-password"): "public",
    ("POST", "/api/public/auth/login"): "public",
    ("POST", "/api/public/auth/refresh"): "public",
    ("POST", "/api/public/auth/register"): "public",
    # Both public by necessity: they are how someone who cannot yet log in
    # proves the address is theirs. The control is the emailed code.
    ("POST", "/api/public/auth/verify-email"): "public",
    ("POST", "/api/public/auth/resend-code"): "public",
    # Stessa necessità, un canale dopo: chi non ha ancora una sessione non può
    # portare un token, quindi il controllo è il codice WhatsApp, non un guard.
    ("POST", "/api/public/auth/verify-phone"): "public",
    ("POST", "/api/public/auth/resend-phone-code"): "public",
    # «Numero sbagliato?»: pubblica perché la sessione non c'è ancora, ma
    # chiede la password — vedi `change_phone`.
    ("POST", "/api/public/auth/change-phone"): "public",
    ("POST", "/api/public/auth/reset-password"): "public",
    ("POST", "/api/public/auth/change-password"): "client",
    ("GET", "/api/public/availability"): "public",
    ("GET", "/api/public/availability/calendar"): "public",
    # Prenotare senza account: pubbliche per definizione. Il controllo è il
    # codice WhatsApp mandato al numero, uno per prenotazione.
    ("POST", "/api/public/guest/code"): "public",
    ("POST", "/api/public/guest/appointments"): "public",
    # Unauthenticated by necessity — Twilio cannot hold our credentials. The
    # control is the Twilio signature check inside the handler, not a dependency.
    ("POST", "/api/public/whatsapp/webhook"): "public",
    # Chiamata da Twilio, protetta dalla firma come il webhook qui sopra.
    ("POST", "/api/public/whatsapp/stato"): "public",
    # Chiamata da Brevo: il controllo è il segreto nell'header Authorization,
    # dentro l'handler; spenta (404) finché il segreto non è configurato.
    ("POST", "/api/public/email/stato"): "public",
    ("GET", "/api/public/collaborators"): "public",
    # Unauthenticated by necessity: an <img> tag cannot send an Authorization
    # header. The control is the 32-byte token in the path — unguessable and
    # non-sequential, so the catalogue cannot be enumerated through it.
    ("GET", "/api/public/product-images/{token}"): "public",
    ("GET", "/api/public/services"): "public",
    ("GET", "/api/public/waitlist"): "client",
    ("POST", "/api/public/waitlist"): "client",
    ("DELETE", "/api/public/waitlist/{entry_id}"): "client",
    ("GET", "/health"): "public",
    # L'app. Le tre pubbliche lo sono per forza: lo stato si chiede prima
    # dell'accesso, l'accesso è dove la sessione comincia, e il rinnovo porta
    # il suo token nel corpo. Le altre parlano della propria sessione.
    ("GET", "/api/app/status"): "public",
    ("POST", "/api/app/auth/login"): "public",
    ("POST", "/api/app/auth/refresh"): "public",
    ("POST", "/api/app/auth/logout"): "app",
    ("GET", "/api/app/me"): "app",
    ("GET", "/api/app/sessions"): "app",
    ("DELETE", "/api/app/sessions/{session_id}"): "app",
    ("PUT", "/api/app/push"): "app",
    ("DELETE", "/api/app/push"): "app",
    # I telefoni di un'altra persona: solo admin.
    ("GET", "/api/admin/team/{user_id}/app-sessions"): "admin",
    ("DELETE", "/api/admin/team/{user_id}/app-sessions/{session_id}"): "admin",
}


def detect_guard(route: APIRoute) -> str:
    """Walk the dependency tree and report which auth dependency guards the route."""
    seen: set[int] = set()
    stack = [route.dependant]
    while stack:
        dep = stack.pop()
        if id(dep) in seen:
            continue
        seen.add(id(dep))
        if dep.call in GUARD_BY_DEPENDENCY:
            return GUARD_BY_DEPENDENCY[dep.call]
        stack.extend(dep.dependencies)
    return "public"


def tutte_le_rotte(contenitore=None, prefisso: str = "") -> list[tuple[str, APIRoute]]:
    """Ogni `APIRoute` dell'applicazione col suo percorso completo, scendendo
    nei router annidati.

    Prima era un `for` su `app.routes`, e funzionava per un dettaglio di
    implementazione: fino a FastAPI 0.115 `include_router` **copiava** le rotte
    dentro `app.routes`, già col prefisso applicato, quindi l'elenco era piatto
    e i percorsi completi.

    Dalla 0.141 non è più così: le rotte restano dentro il router originale e
    l'applicazione ne tiene un involucro, `_IncludedRouter`. `app.routes` passa
    da 103 `APIRoute` a **una**. Provato prima di scrivere questa funzione: con
    quella versione il file falliva su tutte e 103 le voci di
    `EXPECTED_GUARDS`.

    Due cose che l'involucro non fa, e che vanno rifatte qui:

    1. **Non espone `.routes`.** Espone `original_router`, che è l'`APIRouter`
       di partenza. Una ricorsione che cercasse solo `.routes` gli passerebbe
       accanto senza aprirlo — cioè troverebbe zero rotte credendo di aver
       finito. È il primo tentativo, ed è finito nello stesso fallimento di
       prima.
    2. **Il prefisso sta da un'altra parte.** Dentro `original_router` i
       percorsi sono relativi (`/clients`), e `/api/admin` vive in
       `include_context.prefix`. Vanno ricomposti a mano, altrimenti le rotte
       si trovano ma con il nome sbagliato, che ai fini di questa matrice è
       come non trovarle.

    Regge entrambe le versioni: dove le rotte sono già piatte il prefisso resta
    vuoto e i percorsi passano invariati.

    **Perché non ci si appoggia a `app.openapi()`**, che darebbe i percorsi
    completi in una riga: lo schema OpenAPI elenca i percorsi, non le
    dipendenze, e questa matrice deve leggere `route.dependant` per sapere
    *chi* sorveglia cosa. Servono gli oggetti, non la loro descrizione.
    """
    if contenitore is None:
        contenitore = app

    trovate: list[tuple[str, APIRoute]] = []
    for elemento in getattr(contenitore, "routes", []):
        if isinstance(elemento, APIRoute):
            trovate.append((prefisso + elemento.path, elemento))
        elif hasattr(elemento, "original_router"):
            # FastAPI ≥ 0.141. Il prefisso si prende dal contesto di inclusione
            # e non dall'attributo `prefix` del router, perché è
            # `include_router(prefix=...)` a deciderlo al momento del montaggio.
            contesto = getattr(elemento, "include_context", None)
            trovate.extend(tutte_le_rotte(
                elemento.original_router,
                prefisso + getattr(contesto, "prefix", ""),
            ))
        elif hasattr(elemento, "routes"):
            # Router annidati e `Mount`: aperti per attributo e non per nome
            # della classe, che è privato e cambierà ancora.
            trovate.extend(tutte_le_rotte(
                elemento, prefisso + getattr(elemento, "prefix", "")
            ))
        elif hasattr(elemento, "router"):
            trovate.extend(tutte_le_rotte(elemento.router, prefisso))
    return trovate


def actual_guards() -> dict[tuple[str, str], str]:
    found = {}
    for percorso, route in tutte_le_rotte():
        for method in sorted(route.methods - {"HEAD", "OPTIONS"}):
            found[(method, percorso)] = detect_guard(route)
    return found


class TestRouteInventory:
    def test_l_inventario_non_e_vuoto(self):
        """La guardia della guardia, e non è ridondanza.

        Tutto questo file poggia su `actual_guards()`. Se quella funzione
        smette di trovare le rotte — com'è successo davvero provando FastAPI
        0.141, che le avvolge in `_IncludedRouter` — allora
        `test_no_unclassified_routes` **passa lo stesso**: cerca rotte nuove,
        e su un elenco vuoto non ne trova nessuna.

        Cioè il fallimento peggiore di questo file non è rosso, è verde. Le
        altre voci fallirebbero rumorosamente, ma con una riga di codice in più
        in una `try/except` sbagliata potrebbero non farlo, e allora il
        gestionale avrebbe una matrice dei permessi che non guarda niente.

        Questo test è l'unico che se ne accorge subito e lo dice in una riga.
        """
        trovate = actual_guards()
        assert len(trovate) >= len(EXPECTED_GUARDS), (
            f"l'inventario delle rotte ne ha trovate {len(trovate)} invece di almeno "
            f"{len(EXPECTED_GUARDS)}: `tutte_le_rotte()` non sta più scendendo "
            "nell'albero dei router, e questa matrice non protegge più niente"
        )

    def test_una_rotta_nota_e_davvero_sorvegliata(self):
        """Che l'inventario sia pieno non basta: deve anche riconoscere i
        guardiani. Se `detect_guard` smettesse di seguire le dipendenze,
        risponderebbe `public` per tutto — e l'elenco sarebbe pieno di rotte
        classificate male invece che assente."""
        trovate = actual_guards()
        assert trovate[("GET", "/api/admin/clients")] == "staff"
        assert trovate[("POST", "/api/admin/clients")] == "admin"
        assert trovate[("GET", "/health")] == "public"

    def test_no_unclassified_routes(self):
        """A new endpoint must be added to EXPECTED_GUARDS with a deliberate level."""
        new = sorted(set(actual_guards()) - set(EXPECTED_GUARDS))
        assert not new, (
            "Rotte nuove senza livello di permesso dichiarato — aggiungile a "
            f"EXPECTED_GUARDS scegliendo admin/staff/client/public: {new}"
        )

    def test_no_stale_expectations(self):
        removed = sorted(set(EXPECTED_GUARDS) - set(actual_guards()))
        assert not removed, f"Rotte rimosse ma ancora in EXPECTED_GUARDS: {removed}"

    @pytest.mark.parametrize(
        ("endpoint", "expected"),
        sorted(EXPECTED_GUARDS.items()),
        ids=lambda v: f"{v[0]} {v[1]}" if isinstance(v, tuple) else str(v),
    )
    def test_guard_unchanged(self, endpoint, expected):
        found = actual_guards()
        assert found[endpoint] == expected, (
            f"{endpoint[0]} {endpoint[1]}: atteso '{expected}', trovato '{found[endpoint]}'"
        )

    def test_every_admin_route_is_authenticated(self):
        """Nothing under /api/admin may be reachable without a token, except login/refresh."""
        allowed_public = {
            ("POST", "/api/admin/auth/login"),
            ("POST", "/api/admin/auth/refresh"),
        }
        offenders = [
            ep for ep, guard in actual_guards().items()
            if ep[1].startswith("/api/admin") and guard == "public" and ep not in allowed_public
        ]
        assert not offenders, f"Endpoint admin senza autenticazione: {offenders}"


class TestCollaboratorIsDeniedAdminRoutes:
    """Runtime confirmation that the static map matches real behaviour."""

    ADMIN_GETS = [
        "/api/admin/dashboard/stats?period=today",
        "/api/admin/expenses",
        "/api/admin/payments",
        "/api/admin/settings/booking",
        "/api/admin/waitlist",
    ]

    @pytest.mark.parametrize("path", ADMIN_GETS)
    async def test_collaborator_forbidden(self, client, collab_tokens, path):
        resp = await client.get(path, headers=auth(collab_tokens))
        assert resp.status_code == 403, f"{path} raggiungibile da un collaboratore"

    @pytest.mark.parametrize("path", ADMIN_GETS)
    async def test_admin_allowed(self, client, admin_tokens, booking_config, path):
        resp = await client.get(path, headers=auth(admin_tokens))
        assert resp.status_code == 200, f"{path} negato all'admin: {resp.status_code}"

    async def test_collaborator_can_read_shared_data(self, client, collab_tokens):
        """The collaborator role is not locked out of day-to-day work."""
        for path in ("/api/admin/appointments", "/api/admin/clients", "/api/admin/services"):
            resp = await client.get(path, headers=auth(collab_tokens))
            assert resp.status_code == 200, f"{path} negato al collaboratore"

    async def test_collaborator_cannot_write_master_data(self, client, collab_tokens):
        resp = await client.post(
            "/api/admin/services",
            headers=auth(collab_tokens),
            json={
                "name": "Non permesso", "price": 10.0,
                "duration_slots": 1, "category": "Taglio",
            },
        )
        assert resp.status_code == 403
