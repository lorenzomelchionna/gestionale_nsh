"""Quello che l'app manda e riceve su `/api/app`.

Le versioni vecchie restano installate sui telefoni: qui si **aggiunge**, non
si toglie e non si rinomina. Lo controlla `tests/test_contratto_app.py`.
"""
import re
from datetime import datetime
from typing import Annotated, List, Literal, Optional, Union
from urllib.parse import urlsplit

from fastapi import Path
from pydantic import BaseModel, Field, field_validator

from app.utils.posta import Email

Piattaforma = Literal["android", "ios", "web"]
# La colonna è un intero a 32 bit: oltre, il database risponde con un errore.
IdRiga = Annotated[int, Path(ge=1, le=2**31 - 1)]
Versione = Annotated[str, Field(pattern=r"^\d{1,5}(\.\d{1,5}){0,2}$", max_length=20)]


class StatoApp(BaseModel):
    """Cosa deve sapere l'app prima ancora di chiedere l'accesso."""
    versione_minima: Optional[str] = None
    aggiornamento_obbligatorio: bool
    manutenzione: bool
    messaggio: Optional[str] = None
    # Chiave pubblica per iscriversi alle notifiche dal browser.
    push_web_chiave: Optional[str] = None


class AccessoApp(BaseModel):
    email: Email
    password: str = Field(max_length=1000)
    piattaforma: Piattaforma
    dispositivo: Optional[str] = Field(default=None, max_length=100)
    versione: Optional[Versione] = None

    @field_validator("dispositivo")
    @classmethod
    def _solo_testo(cls, valore: Optional[str]) -> Optional[str]:
        # Il nome lo sceglie chi possiede il telefono. I caratteri di
        # controllo non si vedono, e Postgres rifiuta lo zero.
        return "".join(c for c in valore if c.isprintable()).strip() or None if valore else None


class RinnovoApp(BaseModel):
    refresh_token: str = Field(max_length=200)
    versione: Optional[Versione] = None


class ChiSono(BaseModel):
    audience: Literal["staff", "client"]
    # Per mostrarlo. Per decidere cosa si può fare c'è `funzioni`: i ruoli
    # cambieranno, e un'app già installata non deve accorgersene.
    role: Optional[str] = None
    nome: Optional[str] = None
    email: str
    funzioni: List[str]


class TokenApp(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    scade_il: datetime
    persona: ChiSono


class SessioneOut(BaseModel):
    """Un telefono collegato. Niente token e niente indirizzo delle notifiche."""
    model_config = {"from_attributes": True}

    id: int
    piattaforma: str
    dispositivo: Optional[str] = None
    versione_app: Optional[str] = None
    creata_il: datetime
    ultimo_uso: datetime
    scade_il: datetime


class SessioneMia(SessioneOut):
    questa: bool = False


class IscrizioneExpo(BaseModel):
    canale: Literal["expo"]
    indirizzo: str = Field(pattern=r"^Expo(nent)?PushToken\[[A-Za-z0-9_-]{1,100}\]$")


# I servizi push dei browser. È il server a chiamare l'indirizzo che gli dà il
# telefono: senza un elenco, chiunque abbia un account potrebbe farci chiamare
# quello che vuole, anche dentro la rete di Railway.
SERVIZI_PUSH = ("fcm.googleapis.com", "updates.push.services.mozilla.com")
SUFFISSI_PUSH = (".push.apple.com", ".push.services.mozilla.com", ".notify.windows.com")


class ChiaviWeb(BaseModel):
    # Punto P-256 non compresso (65 byte) e segreto (16 byte), in base64url.
    p256dh: str = Field(pattern=r"^[A-Za-z0-9_-]{87}=?$")
    auth: str = Field(pattern=r"^[A-Za-z0-9_-]{22}(==)?$")


class IscrizioneWeb(BaseModel):
    canale: Literal["web"]
    indirizzo: str = Field(max_length=1000)
    chiavi: ChiaviWeb

    @field_validator("indirizzo")
    @classmethod
    def _solo_servizi_push(cls, valore: str) -> str:
        # Solo caratteri da URL: uno spazio o un a capo farebbe leggere a due
        # librerie due indirizzi diversi.
        if not re.fullmatch(r"https://[A-Za-z0-9.-]+/[A-Za-z0-9._~:/?=&%+-]*", valore):
            raise ValueError("Indirizzo non valido")
        host = urlsplit(valore).hostname or ""
        if host not in SERVIZI_PUSH and not host.endswith(SUFFISSI_PUSH):
            raise ValueError("Servizio di notifiche non riconosciuto")
        return valore


Iscrizione = Annotated[
    Union[IscrizioneExpo, IscrizioneWeb], Field(discriminator="canale")
]
