import os
import re

from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import Field, field_validator, model_validator
from functools import lru_cache
from typing import Optional

# Values that only exist so `python seed.py` works on a laptop with no .env.
# This repository is public, so they are not weak secrets — they are published
# ones, and the guard below refuses to boot with them anywhere but development.
_DEV_ONLY_SECRETS = {"changeme", "change_me_in_production", "secret", "test"}
MIN_SECRET_KEY_LENGTH = 32


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file="../.env", extra="ignore")

    # Database
    DATABASE_URL: str = "postgresql+asyncpg://nsh:nshpass@localhost:5432/new_style_hair"

    @field_validator("DATABASE_URL")
    @classmethod
    def _driver_asincrono(cls, value: str) -> str:
        """`postgresql://…` (o `postgres://…`) diventa `postgresql+asyncpg://…`.

        Su Railway `DATABASE_URL` è un riferimento a quella del servizio
        Postgres, che arriva senza driver. Con un indirizzo copiato a mano,
        invece, rigenerare la password del database lascerebbe backend e
        worker con quella vecchia; col riferimento Railway li aggiorna e li
        riavvia da sé, ed è per questo che si usa.
        """
        for prefisso in ("postgresql://", "postgres://"):
            if value.startswith(prefisso):
                return "postgresql+asyncpg://" + value[len(prefisso):]
        return value

    # Redis
    REDIS_URL: str = "redis://localhost:6379/0"

    # JWT
    SECRET_KEY: str = "changeme"
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7

    # Email
    SMTP_HOST: str = "smtp.gmail.com"
    SMTP_PORT: int = 587
    SMTP_USER: str = ""
    SMTP_PASSWORD: str = ""
    EMAILS_FROM_EMAIL: str = "noreply@newstylehair.it"
    EMAILS_FROM_NAME: str = "New Style Hair"
    # Brevo HTTP API (preferred on hosts that block outbound SMTP, e.g. Railway).
    # When set, email is sent via HTTPS instead of SMTP.
    BREVO_API_KEY: str = ""
    # Il segreto che Brevo manda come `Authorization: Bearer …` sul webhook
    # degli stati delle email (`/api/public/email/stato`). Vuoto = webhook
    # spento (404), e il registro resta a «inviato» per le email.
    BREVO_WEBHOOK_TOKEN: str = ""

    # App. Senza la variabile si parte protetti: è «development» a spegnere i
    # controlli, e va scritto apposta (`.env.example`, `docker-compose.yml`).
    APP_ENV: str = "production"

    # Log (vedi app/logging_config.py). `INFO` scrive una riga per richiesta,
    # che a questi volumi sono poche migliaia al giorno; `WARNING` tiene solo
    # errori ed eventi di sicurezza. Sotto `INFO` la traccia degli accessi non
    # c'è più, ed è quella la ragione per cui i log esistono.
    LOG_LEVEL: str = "INFO"

    # Limiti di frequenza sugli endpoint pubblici (vedi app/rate_limit.py).
    # Spegnibile per i test, che fanno decine di login di fila di proposito.
    RATE_LIMIT_ENABLED: bool = True
    # Vuoto = usa REDIS_URL. I test lo puntano su `memory://`, perché la CI
    # ha solo Postgres e un Redis assente farebbe fallire i test sbagliati.
    RATE_LIMIT_STORAGE_URI: str = ""
    FRONTEND_URL: str = "http://localhost:5173"
    # L'indirizzo pubblico di questa API, per i link che escono nelle email e
    # puntano al backend (il file `.ics` della conferma). Su Railway lo ha il
    # backend e il worker lo legge da lì (`.railway/railway.ts`).
    API_URL: str = "http://localhost:8000"

    # Sentry (optional)
    SENTRY_DSN: Optional[str] = Field(default=None)

    # Battito del worker (vedi app/battito.py): l'URL di un heartbeat di
    # Better Stack o di Healthchecks.io. Vuoto = spento.
    HEARTBEAT_URL: Optional[str] = Field(default=None)

    # App (vedi app/api/app.py). La versione più vecchia ancora ammessa, es.
    # "1.2.0": sotto, l'app mostra «Aggiorna». Vuoto = vanno bene tutte.
    APP_VERSIONE_MINIMA: str = ""
    # Il messaggio di manutenzione. Non vuoto = l'app mostra solo quello.
    APP_MANUTENZIONE: str = ""

    @field_validator("APP_VERSIONE_MINIMA")
    @classmethod
    def _versione_leggibile(cls, value: str) -> str:
        """Meglio un backend che non parte (Railway tiene su quello di prima)
        che un refuso in silenzio: ignorato lascerebbe passare tutti, preso
        alla lettera chiuderebbe fuori tutti."""
        value = value.strip()
        if value and not re.fullmatch(r"\d{1,5}(\.\d{1,5}){0,2}", value):
            raise ValueError("APP_VERSIONE_MINIMA deve essere come 1.2.0")
        return value

    # Notifiche ai telefoni (vedi app/services/push.py). Vuote = spente.
    # Le spedisce il worker: al backend serve solo la chiave pubblica, che
    # l'app usa per iscriversi.
    EXPO_ACCESS_TOKEN: str = ""
    VAPID_PUBLIC_KEY: str = ""
    VAPID_PRIVATE_KEY: str = ""

    # Twilio WhatsApp (optional — leave empty to disable)
    TWILIO_ACCOUNT_SID: str = ""
    TWILIO_AUTH_TOKEN: str = ""
    TWILIO_WHATSAPP_FROM: str = ""   # e.g. "whatsapp:+14155238886"
    # Dove Twilio comunica consegnato / letto / non consegnato per ogni
    # messaggio: `https://<backend>/api/public/whatsapp/stato`. Vuoto, il
    # registro dei messaggi si ferma a «inviato».
    TWILIO_STATUS_CALLBACK_URL: str = ""

    # Template WhatsApp approvati da Meta, uno per tipo di messaggio.
    #
    # Servono per i messaggi che **il salone manda per primo**: fuori dalla
    # finestra di 24 ore da un messaggio della cliente, WhatsApp accetta solo
    # testo che Meta ha già approvato, e rifiuta il testo libero (errore
    # 63016). Le risposte dalla pagina Chat non passano di qui — quelle sono
    # dentro la finestra per definizione, visto che esistono perché la cliente
    # ha scritto.
    #
    # Vuote finché Meta non approva: in quel caso si continua a mandare testo
    # libero, che è ciò che serve per provare in Sandbox. Non è un ripiego per
    # la produzione — lì senza template il messaggio non parte e basta.
    # Auguri e reset password non ne hanno uno: vanno solo per email.
    # Il perché sta in `notifications.py`, accanto alle due funzioni.
    TWILIO_TEMPLATE_CONFERMA: str = ""
    TWILIO_TEMPLATE_PROMEMORIA: str = ""
    TWILIO_TEMPLATE_VERIFICA: str = ""
    # Il salone rifiuta, annulla o sposta (2026-12-20). Finché non ci sono
    # tutti e quattro non ne parte nessuno, nemmeno come testo libero: vedi
    # `whatsapp.avvisi_cliente_accesi`.
    TWILIO_TEMPLATE_RIFIUTO: str = ""
    TWILIO_TEMPLATE_MODIFICA_RIFIUTATA: str = ""
    TWILIO_TEMPLATE_ANNULLAMENTO: str = ""
    TWILIO_TEMPLATE_SPOSTAMENTO: str = ""

    @model_validator(mode="after")
    def _refuse_published_secrets_outside_development(self) -> "Settings":
        """Fail to start rather than run on a key anyone can read on GitHub.

        SECRET_KEY signs the tokens of admins, collaborators and clients alike,
        so booting with the default is not a weak configuration, it is an open
        door: anyone can mint themselves an admin token. The failure this
        guards against is silent — a variable lost while recreating a service,
        a typo in a rename — and the deploy is automatic, so nobody is watching
        at the moment it would happen.
        """
        if self.APP_ENV == "development":
            # Railway mette questa variabile in ogni servizio.
            if os.getenv("RAILWAY_ENVIRONMENT_ID") or os.getenv("RAILWAY_ENVIRONMENT"):
                raise ValueError("APP_ENV=development su Railway: imposta production.")
            return self
        if self.SECRET_KEY in _DEV_ONLY_SECRETS:
            raise ValueError(
                f"SECRET_KEY è ancora il valore di sviluppo con APP_ENV={self.APP_ENV}. "
                "Questo repository è pubblico: quella chiave la conoscono tutti. "
                "Imposta una chiave vera prima di avviare."
            )
        if len(self.SECRET_KEY) < MIN_SECRET_KEY_LENGTH:
            raise ValueError(
                f"SECRET_KEY è lunga {len(self.SECRET_KEY)} caratteri, "
                f"il minimo è {MIN_SECRET_KEY_LENGTH}. Generane una con "
                "`python -c \"import secrets; print(secrets.token_hex(32))\"`."
            )
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()


def canale_assente(nome: str) -> None:
    """Un messaggio non è partito perché il canale non è configurato.

    In sviluppo è normale. In produzione vuol dire una variabile persa, e
    tornare senza errore farebbe segnare come mandati promemoria e buoni che
    nessuno ha ricevuto.
    """
    if settings.APP_ENV not in ("development", "test"):
        raise RuntimeError(f"{nome} non configurato")
