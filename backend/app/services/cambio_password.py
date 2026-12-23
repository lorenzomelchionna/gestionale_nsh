"""Cambiare la propria password: staff e clienti, stesse regole."""
import logging
from typing import Optional, Union

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import CAMBIO_PASSWORD_KO, evento
from app.models.client import ClientAccount
from app.models.sessione_app import SessioneApp
from app.models.user import User
from app.schemas.common import TokenResponse
from app.services import sessioni_app
from app.services.sessioni_sito import token_per
from app.utils.auth import hash_password, verify_password


async def cambia(
    db: AsyncSession, soggetto: Union[User, ClientAccount], attuale: str, nuova: str,
    *, questa: Optional[SessioneApp],
) -> Optional[TokenResponse]:
    """Password nuova, e fuori tutti gli altri dispositivi.

    La password attuale serve perché chi passa davanti a uno schermo lasciato
    aperto non possa prendersi l'account.

    Torna i token nuovi per il browser da cui si sta cambiando: quelli che ha
    in mano non valgono più. Dall'app torna `None`: la sua sessione (`questa`)
    resta aperta, e un token del sito in mano a un telefono non si potrebbe
    chiudere da lontano.
    """
    if not await verify_password(attuale, soggetto.password_hash):
        evento(CAMBIO_PASSWORD_KO, logging.WARNING, id_account=soggetto.id)
        raise HTTPException(status_code=400, detail="Password attuale non corretta")
    if nuova == attuale:
        raise HTTPException(
            status_code=400, detail="La nuova password deve essere diversa da quella attuale"
        )
    soggetto.password_hash = await hash_password(nuova)
    await sessioni_app.chiudi_tutte(
        db, soggetto, "password_cambiata", tranne=questa.id if questa else None
    )
    # Prima di rispondere: «fatto» deve voler dire che gli altri sono già fuori.
    await db.commit()
    return None if questa else token_per(soggetto)
