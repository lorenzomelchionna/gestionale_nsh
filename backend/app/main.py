import logging
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from slowapi.errors import RateLimitExceeded
from sqlalchemy.exc import DBAPIError

from app.version import __version__
from app.audit import RegistroAccessi
from app.config import settings
from app.logging_config import setup_logging
from app.osservabilita import avvia_sentry
from app.rate_limit import limiter, rate_limit_handler
from app.utils.errori_db import errore_di_chi_scrive

# Prima di qualunque altra cosa: da qui in poi anche gli errori di avvio
# hanno un posto dove finire.
setup_logging()
log = logging.getLogger("nsh")

# Sentry, solo con SENTRY_DSN impostato. Cosa parte e cosa no: `app/osservabilita.py`.
avvia_sentry("backend")

# Admin routers
from app.api.admin.auth import router as admin_auth_router
from app.api.admin.collaborators import router as collaborators_router
from app.api.admin.clients import router as clients_router
from app.api.admin.services import router as services_router
from app.api.admin.appointments import router as appointments_router
from app.api.admin.availability import router as availability_router
from app.api.admin.products import router as products_router
from app.api.admin.payments import router as payments_router
from app.api.admin.gift_cards import router as gift_cards_router
from app.api.admin.expenses import router as expenses_router
from app.api.admin.absences import router as absences_router
from app.api.admin.settings import router as settings_router
from app.api.admin.dashboard import router as dashboard_router
from app.api.admin.messaging import router as messaging_router
from app.api.admin.extra_days import router as extra_days_router
from app.api.admin.waitlist import router as waitlist_router
from app.api.admin.chat import router as chat_router
from app.api.admin.team import router as team_router
from app.api.admin.registro import router as registro_router

# App (un'interfaccia per chi entra: staff o cliente)
from app.api.app import router as app_router

# Public routers
from app.api.auth import router as unified_auth_router
from app.api.public.auth import router as public_auth_router
from app.api.public.booking import router as booking_router
from app.api.public.guest import router as guest_router
from app.api.public.whatsapp import router as whatsapp_router
from app.api.public.product_images import router as product_images_router
from app.api.public.calendario import router as calendario_router
from app.api.public.email_stato import router as email_stato_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    log.info(
        "avvio",
        extra={"ambiente": settings.APP_ENV, "livello_log": settings.LOG_LEVEL},
    )
    yield
    log.info("arresto")


def documentazione_api(app_env: str) -> dict:
    """Swagger, ReDoc e lo schema OpenAPI solo in sviluppo.

    Fino al 2026-11-10 `/docs` e `/openapi.json` rispondevano a chiunque in
    produzione: la mappa completa delle rotte, coi parametri e con quali
    sono pubbliche. Non apre niente da sola — i permessi li controlla ogni
    rotta (`test_permissions_matrix.py`) — ma risparmia il lavoro a chi
    cerca un punto debole, e al salone non serve: il gestionale non la usa.
    In locale resta su http://localhost:8000/docs.
    """
    if app_env == "development":
        return {}
    return {"docs_url": None, "redoc_url": None, "openapi_url": None}


app = FastAPI(
    title="New Style Hair – Gestionale",
    version=__version__,
    description="API per il gestionale del salone New Style Hair",
    lifespan=lifespan,
    **documentazione_api(settings.APP_ENV),
)

# Rate limiting sugli endpoint pubblici. `app.state.limiter` è dove slowapi
# lo cerca; senza il gestore dedicato, un 429 finirebbe nel gestore generico
# di Exception qui sotto e uscirebbe come «Errore interno del server».
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, rate_limit_handler)

# Registro degli accessi: una riga per richiesta servita. Aggiunto **prima**
# di CORS, quindi sta dentro: starlette impila i middleware al contrario
# dell'ordine di registrazione. Così anche il 500 che risponde lui esce con le
# intestazioni CORS, e il browser lo legge. Il prezzo è che i preflight, a cui
# risponde CORS da solo, non finiscono nel registro.
app.add_middleware(RegistroAccessi)

# CORS — FRONTEND_URL drives production origins; localhost:5173 always allowed for dev
_cors_origins = list({settings.FRONTEND_URL, "http://localhost:5173"})
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    # Senza, il browser non lascia leggere il nome del file esportato né
    # l'identificativo da dare a chi cerca un errore nei log.
    expose_headers=["Content-Disposition", "X-Request-ID"],
)


@app.exception_handler(DBAPIError)
async def errore_dati(request: Request, exc: DBAPIError):
    """Un valore che il database rifiuta è un errore di chi l'ha mandato.

    Rete sotto i controlli degli schemi: un testo troppo lungo, un numero fuori
    misura, un carattere nullo o un id che non esiste più rispondevano 500, e
    chi lavora non sapeva cosa correggere. Il resto resta un 500.
    """
    motivo = errore_di_chi_scrive(exc)
    if motivo is None:
        raise exc
    codice, testo, livello = motivo
    log.log(
        livello, "dati rifiutati dal database",
        exc_info=exc if livello >= logging.ERROR else None,
        extra={"metodo": request.method, "percorso": request.url.path, "stato": codice},
    )
    return JSONResponse(status_code=codice, content={"detail": testo})


# Global error handler
@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    """La risposta al chiamante resta volutamente muta; il log no.

    Ultima rete: gli errori delle rotte li gestisce già `RegistroAccessi`. Qui
    arriva solo quello che esplode fuori da lì (CORS, `/health`).

    `exc_info` porta lo stack completo. Va nei log, non nella risposta: al
    chiamante un percorso di file e un frammento di query direbbero come è
    fatto l'interno del servizio.
    """
    log.error(
        "errore non gestito",
        exc_info=exc,
        extra={"metodo": request.method, "percorso": request.url.path},
    )
    return JSONResponse(
        status_code=500,
        content={"detail": "Errore interno del server"},
    )


# ── Admin API (/api/admin/...) ────────────────────────────────────
ADMIN_PREFIX = "/api/admin"

app.include_router(admin_auth_router, prefix=ADMIN_PREFIX)
app.include_router(collaborators_router, prefix=ADMIN_PREFIX)
app.include_router(clients_router, prefix=ADMIN_PREFIX)
app.include_router(services_router, prefix=ADMIN_PREFIX)
app.include_router(appointments_router, prefix=ADMIN_PREFIX)
app.include_router(availability_router, prefix=ADMIN_PREFIX)
app.include_router(products_router, prefix=ADMIN_PREFIX)
app.include_router(payments_router, prefix=ADMIN_PREFIX)
app.include_router(gift_cards_router, prefix=ADMIN_PREFIX)
app.include_router(expenses_router, prefix=ADMIN_PREFIX)
app.include_router(absences_router, prefix=ADMIN_PREFIX)
app.include_router(settings_router, prefix=ADMIN_PREFIX)
app.include_router(dashboard_router, prefix=ADMIN_PREFIX)
app.include_router(messaging_router, prefix=ADMIN_PREFIX)
app.include_router(extra_days_router, prefix=ADMIN_PREFIX)
app.include_router(waitlist_router, prefix=ADMIN_PREFIX)

# ── Public API (/api/public/...) ──────────────────────────────────
PUBLIC_PREFIX = "/api/public"

app.include_router(chat_router, prefix=ADMIN_PREFIX)
app.include_router(team_router, prefix=ADMIN_PREFIX)
app.include_router(registro_router, prefix=ADMIN_PREFIX)

# Shared sign-in, used by the single login screen. Not under /api/admin or
# /api/public because it serves both and may return either kind of token.
app.include_router(unified_auth_router, prefix="/api")

# L'app: accesso, sessioni e notifiche. Per il resto usa le rotte qui sopra.
app.include_router(app_router, prefix="/api")

app.include_router(public_auth_router, prefix=PUBLIC_PREFIX)
app.include_router(booking_router, prefix=PUBLIC_PREFIX)
app.include_router(guest_router, prefix=PUBLIC_PREFIX)
app.include_router(whatsapp_router, prefix=PUBLIC_PREFIX)
app.include_router(product_images_router, prefix=PUBLIC_PREFIX)
app.include_router(calendario_router, prefix=PUBLIC_PREFIX)
app.include_router(email_stato_router, prefix=PUBLIC_PREFIX)


@app.get("/health")
async def health():
    # La versione qui è il modo più corto per sapere cosa gira davvero dopo
    # un deploy: `curl …/health`.
    return {"status": "ok", "version": __version__}
