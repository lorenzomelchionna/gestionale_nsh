"""Chi è questa persona: email e password, staff o cliente.

Lo usano due porte, la schermata di accesso del sito (`api/auth.py`) e quella
dell'app (`api/app.py`). Sta in un posto solo perché i rifiuti — account
spento, email o telefono non verificati — devono essere gli stessi: una porta
che ne dimentica uno diventa il modo per aggirarlo.
"""
from typing import Union

from fastapi import HTTPException, status
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import LOGIN_BLOCCATO, evento, login_fallito, login_riuscito
from app.logging_config import maschera_email
from app.models.client import ClientAccount, scheda_eliminata
from app.models.user import User
from app.services import phone_verification
from app.utils.auth import verifica_a_vuoto, verify_password

# Detto solo a chi ha scritto la password giusta. Senza, entrava e a ogni
# prenotazione leggeva «Profilo cliente non trovato», senza sapere che fare.
SCHEDA_ELIMINATA = "La tua scheda non è più attiva. Contatta il salone per riattivarla."


async def riconosci(
    db: AsyncSession, email: str, password: str
) -> Union[User, ClientAccount, JSONResponse]:
    """La persona, oppure la risposta di rifiuto già pronta.

    I rifiuti sono `HTTPException`, tranne quello del telefono non verificato:
    porta un campo in più (`phone`) e torna come `JSONResponse`, che chi
    chiama deve restituire così com'è.
    """
    result = await db.execute(select(User).where(User.email == email))
    user = result.scalar_one_or_none()
    if user and await verify_password(password, user.password_hash):
        if not user.is_active:
            # Password giusta su un account chiuso: da distinguere da una
            # password sbagliata, perché significa che quella credenziale
            # circola ancora ed è ancora valida.
            evento(
                LOGIN_BLOCCATO, tipo="staff", id_account=user.id,
                email=maschera_email(user.email), motivo="account_disattivato",
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, detail="Account disabilitato"
            )
        login_riuscito(tipo="staff", id_account=user.id, email=user.email)
        return user

    account_result = await db.execute(
        select(ClientAccount).where(ClientAccount.email == email)
    )
    account = account_result.scalar_one_or_none()
    if account and await verify_password(password, account.password_hash):
        if not account.is_active:
            evento(
                LOGIN_BLOCCATO, tipo="client", id_account=account.id,
                email=maschera_email(account.email), motivo="account_disattivato",
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, detail="Account disabilitato"
            )
        if not account.email_verified:
            # The portal's own login refuses these; this screen has to agree, or
            # it becomes the way around email verification.
            evento(
                LOGIN_BLOCCATO, tipo="client", id_account=account.id,
                email=maschera_email(account.email), motivo="email_non_verificata",
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Indirizzo email non ancora verificato. Inserisci il codice che ti abbiamo inviato.",
            )
        if not account.phone_verified:
            # Stessa logica, un canale dopo — vedi la nota sull'indirizzo qui
            # sopra: la schermata unica deve rifiutare quello che rifiuta il
            # portale, o diventa la scorciatoia per aggirarlo.
            evento(
                LOGIN_BLOCCATO, tipo="client", id_account=account.id,
                email=maschera_email(account.email), motivo="telefono_non_verificato",
            )
            # Con il numero a cui va il codice, da scrivere sulla schermata
            # del codice: vedi lo stesso punto in `public/auth.py`.
            return JSONResponse(status_code=status.HTTP_403_FORBIDDEN, content={
                "detail": "Numero di telefono non ancora verificato. Inserisci il codice che ti abbiamo inviato su WhatsApp.",
                "phone": await phone_verification.numero_in_verifica(db, account),
            })
        if await scheda_eliminata(db, account):
            evento(
                LOGIN_BLOCCATO, tipo="client", id_account=account.id,
                email=maschera_email(account.email), motivo="scheda_eliminata",
            )
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=SCHEDA_ELIMINATA)
        login_riuscito(tipo="client", id_account=account.id, email=account.email)
        return account

    # Deliberately identical whether the address is unknown or the password is
    # wrong, so the response cannot be used to find out who has an account.
    #
    # Il log invece la distinzione la fa, e deve farla: «cento tentativi su un
    # indirizzo che esiste» è qualcuno che sta forzando un account preciso,
    # «cento indirizzi che non esistono» è qualcuno che sta provando una lista
    # comprata. Sono due fatti diversi e richiedono risposte diverse. La
    # differenza non esce dall'API, resta qui.
    if not (user or account):
        await verifica_a_vuoto(password)
    login_fallito(
        email=email,
        motivo="password_errata" if (user or account) else "account_inesistente",
    )
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED, detail="Credenziali non valide"
    )
