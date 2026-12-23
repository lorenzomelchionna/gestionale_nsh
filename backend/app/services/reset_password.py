"""Il link «password dimenticata» del portale.

Il token è firmato e non sta nel database: chi legge una copia del database
non trova link da usare, e chiederne un secondo non spegne il primo — cosa
che permetteva, conoscendo un'email, di annullare di continuo il link appena
arrivato alla sua proprietaria.

Dentro la firma c'è l'hash della password attuale: appena la password cambia,
da qualunque strada, tutti i link in giro smettono di valere. È anche ciò che
li rende validi una volta sola.
"""
import base64
import hashlib
import hmac
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.client import ClientAccount

DURATA = timedelta(hours=2)


def _firma(account: ClientAccount, scadenza: int) -> str:
    testo = (
        f"reset:{account.id}:{scadenza}:{account.password_hash}:{account.versione_sessioni}"
    )
    grezza = hmac.new(settings.SECRET_KEY.encode(), testo.encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(grezza).decode().rstrip("=")


def crea(account: ClientAccount, durata: timedelta = DURATA) -> str:
    scadenza = int((datetime.now(timezone.utc) + durata).timestamp())
    return f"{account.id}-{scadenza}-{_firma(account, scadenza)}"


class TokenScaduto(Exception):
    def __init__(self, id_account: int):
        self.id_account = id_account


async def account_di(db: AsyncSession, token: str) -> Optional[ClientAccount]:
    """L'account di un link valido, bloccato fino al commit. `None` se il link
    non è buono; `TokenScaduto` se lo era."""
    parti = token.split("-", 2)
    if len(parti) != 3 or not all(p.isascii() and p.isdigit() and len(p) <= 12 for p in parti[:2]):
        return None
    id_account, scadenza = int(parti[0]), int(parti[1])
    if id_account >= 2**31:
        return None
    account = (await db.execute(
        select(ClientAccount).where(ClientAccount.id == id_account).with_for_update()
    )).scalar_one_or_none()
    if account is None or not hmac.compare_digest(
        parti[2].encode(), _firma(account, scadenza).encode()
    ):
        return None
    if scadenza < datetime.now(timezone.utc).timestamp():
        raise TokenScaduto(account.id)
    return account
