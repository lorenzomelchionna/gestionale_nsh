"""L'impianto dei log: dove vanno, che forma hanno, cosa non devono contenere.

Fino a oggi `backend/app/` non aveva una sola riga di logging. Le uniche tracce
erano una ventina di `print()` sparsi nelle notifiche, che finiscono sì nello
stdout di Railway ma senza livello, senza data, senza modo di dire a quale
richiesta appartengano. Tutto il resto era silenzio: un 500 spariva senza
lasciare niente, un login sbagliato non si distingueva da uno riuscito, e un
accesso con un token rubato non si distingueva da nessun'altra cosa.

Perché è un problema di sicurezza e non di comodità: l'art. 33 GDPR chiede di
notificare una violazione entro 72 ore **dicendo quali dati sono stati
toccati**. Senza log quella frase non si può scrivere. Non "è difficile":
proprio non ci sono i dati per scriverla, e in un gestionale di salone i dati
in questione sono nomi, telefoni, date di nascita e note sulle clienti.

Tre scelte che vale la pena spiegare.

**Su stdout, non su file.** Railway raccoglie lo stdout del processo; un file
dentro il container sparirebbe al prossimo deploy, che qui capita a ogni push.

**JSON in produzione, testo in sviluppo.** In produzione i log si filtrano
(«tutte le richieste di quell'account quel giorno»), e filtrare del testo
libero significa scrivere regex. In locale invece si leggono con gli occhi.

**Cosa non ci finisce dentro.** Un log di sicurezza è a sua volta un archivio
di dati personali: scritto male raddoppia il problema invece di risolverlo, e
un log che copia le password in chiaro è una violazione in sé. Qui gli
indirizzi email vengono mascherati e i campi che sanno di segreto vengono
sostituiti *dal filtro*, non dalla buona volontà di chi scrive la chiamata —
perché la buona volontà regge finché qualcuno non aggiunge in fretta un
`logger.info(f"payload={payload}")`.
"""
import json
import logging
import re
import sys
from contextvars import ContextVar
from typing import Any

from app.config import settings

# ── Correlazione ──────────────────────────────────────────────────────
#
# Un log utile non è un elenco di righe, è la possibilità di prendere una
# richiesta e vedere tutto quello che ha fatto. Queste due variabili di
# contesto viaggiano con la richiesta — anche attraverso gli `await`, che è il
# motivo per cui sono `ContextVar` e non variabili globali — e finiscono in
# ogni riga scritta mentre quella richiesta è in corso.

id_richiesta: ContextVar[str] = ContextVar("id_richiesta", default="-")

# Chi sta chiamando, quando è noto: `admin:3`, `client:41`, `anonimo`. È il
# campo che dopo un furto di credenziali permette di rispondere alla domanda
# vera, cioè non «qualcuno è entrato» ma «ha guardato le schede di chi».
attore: ContextVar[str] = ContextVar("attore", default="anonimo")


# ── Riduzione del danno ───────────────────────────────────────────────

# I nomi di campo che non vengono mai scritti, qualunque sia il valore.
# Confronto per sottostringa sul nome in minuscolo, così `new_password`,
# `password_hash` e `reset_token` ricadono tutti qui senza doverli elencare.
#
# `code` c'è perché il codice di verifica via email è a tutti gli effetti una
# credenziale. Ha però un costo da conoscere: un campo chiamato `status_code`
# verrebbe oscurato anche lui. Per questo i campi di questo modulo si chiamano
# `stato` e non `status_code` — la regola per chi aggiunge log è che il nome
# non contenga le parole qui sotto se il valore non è un segreto.
CAMPI_SEGRETI = (
    "password", "token", "secret", "api_key", "apikey", "authorization",
    "hash", "credential", "cookie", "otp", "codice", "code",
)

SOSTITUTO = "«omesso»"

# Rete di sicurezza sul testo del messaggio, per quello che sfugge ai campi:
# un JWT (tre blocchi base64 separati da punti) e un header Bearer.
_JWT = re.compile(r"\beyJ[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]+")
_BEARER = re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._\-]+")


def maschera_email(indirizzo: str | None) -> str:
    """`mario.rossi@gmail.com` → `m***i@gmail.com`.

    L'indirizzo per intero non serve e costa: serve riconoscere *quale*
    account, e per quello basta questo. Il caso che rende la maschera
    obbligatoria è il login fallito — lì l'indirizzo digitato può essere di
    una persona che con questo salone non c'entra niente, e scriverlo per
    esteso vorrebbe dire raccogliere dati di terzi in un file di log.

    Un dominio invece resta in chiaro: non identifica nessuno e distinguere
    `@gmail.com` da un dominio mai visto è utile quando si guarda una raffica
    di tentativi.
    """
    if not indirizzo or "@" not in indirizzo:
        return SOSTITUTO
    locale, _, dominio = indirizzo.partition("@")
    if len(locale) <= 2:
        return f"{locale[:1]}***@{dominio}"
    return f"{locale[0]}***{locale[-1]}@{dominio}"


def maschera_telefono(numero: str | None) -> str:
    """`+393331234567` → `+39***4567`.

    Le ultime quattro cifre bastano a farsi dire da chi chiama «sì, è il mio
    numero», che è l'unica cosa per cui serve in un log. Il prefisso resta
    perché distinguere un numero italiano da uno che non lo è vale qualcosa
    quando si guarda del traffico che non torna.
    """
    if not numero:
        return SOSTITUTO
    cifre = "".join(c for c in numero if c.isdigit())
    if len(cifre) < 4:
        return SOSTITUTO
    prefisso = "+" if numero.strip().startswith("+") else ""
    return f"{prefisso}{cifre[:2]}***{cifre[-4:]}"


# Dentro un testo libero: un messaggio d'errore, un traceback, una riga
# scritta in fretta. Un `IntegrityError` di Postgres riporta il valore
# duplicato per intero — «Key (email)=(…)» — e il traceback lo ripete.
# Non preceduta da `*`: un indirizzo già mascherato (`m***i@gmail.com`) non
# va mascherato una seconda volta.
_EMAIL = re.compile(r"(?<![*\w.%+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
# Nove cifre o più, con spazi o trattini in mezzo: un numero di telefono.
# Gli id (fino a qualche migliaio), le date e gli anni restano.
# Un id intero (UUID, o 32 cifre esadecimali come l'id di richiesta e quello
# degli eventi di Sentry) si riconosce per primo e resta com'è: le cifre al
# suo interno sembravano un telefono nel 15% dei casi, e l'id nei log non
# corrispondeva più a quello dell'header `X-Request-ID`. Si protegge la forma
# esatta e non «cifre vicine a lettere», che lascerebbe scoperti numeri veri.
_TELEFONO = re.compile(
    r"(?P<id>\b(?:[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}|[0-9a-fA-F]{32})\b)"
    r"|\+?\d(?:[\s-]?\d){8,}"
)
# `password=…`, `token: …`. Non un segnaposto come `token=%s`: il valore
# vero arriva negli argomenti, che il filtro ripulisce a parte, e sostituire
# il `%s` romperebbe la formattazione della riga.
_COPPIA_SEGRETA = re.compile(r"(?i)\b(password|token|secret|codice|code|otp)(\s*[=:]\s*)(?!%)[^\s&,;]+")


# Dove arrivano le notifiche di un telefono. Chi li conosce può scrivergli, e
# nel web push il segreto è il percorso: resta solo il nome del servizio.
_EXPO = re.compile(r"\bExpo(?:nent)?PushToken\[[^\]]*\]?")
_WEB_PUSH = re.compile(
    r"(https://(?:[\w-]+\.)*(?:push\.apple\.com|fcm\.googleapis\.com"
    r"|push\.services\.mozilla\.com|notify\.windows\.com))/[^\s'\"),]*"
)


# Un errore di PostgreSQL riporta la riga intera («Failing row contains (12,
# Giulia, …)»): nome, nota, data di nascita. `hide_parameters` toglie i valori
# della query, non questi. Può andare a capo, perché una nota va a capo: si
# taglia fino a dove ricomincia il testo di SQLAlchemy o del traceback.
_DETTAGLIO_SQL = re.compile(
    r"(?s)\bDETAIL:\s.*?(?=\n(?:HINT|CONTEXT):|\n\[SQL:|\n\[parameters:|\n\(Background on this error"
    r"|\n\n(?:The above exception|During handling)|\Z)"
)
# asyncpg, su un valore del tipo sbagliato, lo cita per intero.
_VALORE_SQL = re.compile(r"(invalid input for query argument \$\d+: ).*")


def ripulisci_testo(testo: str) -> str:
    """Un testo senza segreti e con email e telefoni mascherati.

    Lo usano il filtro dei log, il formatter per i traceback e Sentry
    (`app/osservabilita.py`): stesse regole ovunque un testo esca.
    """
    testo = _DETTAGLIO_SQL.sub(f"DETAIL: {SOSTITUTO}", testo)
    testo = _VALORE_SQL.sub(lambda m: f"{m.group(1)}{SOSTITUTO}", testo)
    testo = _JWT.sub(SOSTITUTO, testo)
    testo = _BEARER.sub(SOSTITUTO, testo)
    testo = _EXPO.sub(SOSTITUTO, testo)
    testo = _WEB_PUSH.sub(lambda m: f"{m.group(1)}/{SOSTITUTO}", testo)
    testo = _COPPIA_SEGRETA.sub(lambda m: f"{m.group(1)}{m.group(2)}{SOSTITUTO}", testo)
    testo = _EMAIL.sub(lambda m: maschera_email(m.group(0)), testo)
    return _TELEFONO.sub(lambda m: m.group(0) if m.group("id") else maschera_telefono(m.group(0)), testo)


def _ripulisci(valore: Any) -> Any:
    if isinstance(valore, str):
        return ripulisci_testo(valore)
    # Celery mette gli argomenti del compito in un dizionario: un avviso allo
    # staff da ritentare porta con sé gli indirizzi rimasti senza.
    if isinstance(valore, dict):
        return {k: _ripulisci(v) for k, v in valore.items()}
    if isinstance(valore, list):
        return [_ripulisci(v) for v in valore]
    return valore


class FiltroSegreti(logging.Filter):
    """Toglie dai log quello che non deve uscirne.

    Sta come filtro e non come regola di stile perché una regola di stile la
    si dimentica. Qui invece qualunque riga passa di qui, comprese quelle che
    scriverà qualcuno fra un anno senza aver letto questo file.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        for nome, valore in list(record.__dict__.items()):
            if any(s in nome.lower() for s in CAMPI_SEGRETI):
                record.__dict__[nome] = SOSTITUTO
            else:
                record.__dict__[nome] = _ripulisci(valore)

        if isinstance(record.msg, str):
            record.msg = _ripulisci(record.msg)
        if record.args:
            if isinstance(record.args, dict):
                record.args = {k: _ripulisci(v) for k, v in record.args.items()}
            else:
                record.args = tuple(_ripulisci(a) for a in record.args)
        return True


class ContestoRichiesta(logging.Filter):
    """Appiccica id di richiesta e attore a ogni riga."""

    def filter(self, record: logging.LogRecord) -> bool:
        if not hasattr(record, "richiesta"):
            record.richiesta = id_richiesta.get()
        if not hasattr(record, "attore"):
            record.attore = attore.get()
        return True


# Gli attributi che `LogRecord` ha sempre: tutto ciò che *non* è in questo
# elenco è un campo aggiunto da chi ha scritto la chiamata, e va nel JSON.
_STANDARD = frozenset(vars(logging.LogRecord("", 0, "", 0, "", (), None)).keys()) | {
    "message", "asctime", "taskName",
}

# I quattro valori che Railway riconosce sono `debug`, `info`, `warn`, `error`;
# Python ne produce altri due (`WARNING`, `CRITICAL`). La documentazione dice
# che i livelli vengono «accostati al più vicino», ma quale sia il più vicino a
# `CRITICAL` è una supposizione — e una supposizione sbagliata farebbe sparire
# dai filtri proprio le righe più gravi. Meglio dirlo noi.
_LIVELLI = {
    "DEBUG": "debug",
    "INFO": "info",
    "WARNING": "warn",
    "ERROR": "error",
    "CRITICAL": "error",
}


class FormatoJson(logging.Formatter):
    """Una riga = un oggetto JSON. Per i log di produzione.

    Due nomi di campo sono in inglese in mezzo a tutti gli altri in italiano, e
    non è una svista: `level` e `message` sono le **uniche due chiavi che
    Railway interpreta** invece di limitarsi a indicizzarle. Tutto il resto
    diventa un attributo su cui filtrare con `@nome:valore`, e lì il nome lo
    scegliamo noi.

    Il costo di sbagliarli è stato misurato, non immaginato. La prima versione
    scriveva `livello`: in produzione ogni riga risultava `info` — Railway
    considera `info` tutto ciò che arriva su stdout senza un `level` che
    riconosce — e `@level:warn` non trovava niente. Cioè i login falliti erano
    `WARNING` nel codice e indistinguibili dal traffico normale nel posto in
    cui quei log si guardano davvero. L'unica ragione per cui un login fallito
    è `WARNING` è potersi filtrare, quindi il campo sbagliato annullava la
    scelta.
    """

    def formatException(self, ei) -> str:
        return ripulisci_testo(super().formatException(ei))

    def format(self, record: logging.LogRecord) -> str:
        riga: dict[str, Any] = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": _LIVELLI.get(record.levelname, record.levelname.lower()),
            "logger": record.name,
            "message": record.getMessage(),
            "richiesta": getattr(record, "richiesta", "-"),
            "attore": getattr(record, "attore", "anonimo"),
        }
        for nome, valore in record.__dict__.items():
            if nome in _STANDARD or nome in riga or nome.startswith("_"):
                continue
            riga[nome] = valore
        if record.exc_info:
            riga["eccezione"] = self.formatException(record.exc_info)
        # `default=str` perché un `Decimal` o una `date` finiti in un campo non
        # devono far esplodere il logging: un log che solleva è peggio di un
        # log impreciso.
        return json.dumps(riga, ensure_ascii=False, default=str)


class FormatoLeggibile(logging.Formatter):
    """Per lo sviluppo: la stessa roba, ma da leggere con gli occhi."""

    def __init__(self) -> None:
        super().__init__("%(asctime)s %(levelname)-7s %(name)s [%(richiesta)s %(attore)s] %(message)s",
                         datefmt="%H:%M:%S")

    def formatException(self, ei) -> str:
        return ripulisci_testo(super().formatException(ei))

    def format(self, record: logging.LogRecord) -> str:
        base = super().format(record)
        extra = {
            n: v for n, v in record.__dict__.items()
            if n not in _STANDARD and n not in ("richiesta", "attore") and not n.startswith("_")
        }
        return f"{base} {extra}" if extra else base


def setup_logging() -> None:
    """Da chiamare una volta all'avvio, prima di servire richieste.

    Riconfigura il logger radice invece di aggiungersi: uvicorn ne installa uno
    suo, e senza `handlers.clear()` ogni riga uscirebbe due volte.
    """
    livello = getattr(logging, settings.LOG_LEVEL.upper(), logging.INFO)

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(
        FormatoLeggibile() if settings.APP_ENV == "development" else FormatoJson()
    )
    handler.addFilter(ContestoRichiesta())
    # L'ordine conta: il filtro dei segreti è l'ultimo aggiunto, quindi
    # l'ultimo a passare sul record prima che il formatter lo scriva.
    handler.addFilter(FiltroSegreti())

    radice = logging.getLogger()
    radice.handlers.clear()
    radice.addHandler(handler)
    radice.setLevel(livello)

    # uvicorn tiene un suo access log, con lo stesso contenuto del nostro ma
    # senza attore né id di richiesta. Due righe per richiesta, di cui una
    # meno utile, è solo rumore che rende più caro cercare.
    logging.getLogger("uvicorn.access").disabled = True
    for rumoroso in ("uvicorn.error", "sqlalchemy.engine", "multipart", "httpx"):
        logging.getLogger(rumoroso).setLevel(max(livello, logging.WARNING))
