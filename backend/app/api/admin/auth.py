import logging
from typing import Annotated
from fastapi import Request, APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from app.audit import (
    LOGIN_BLOCCATO, TOKEN_RIFIUTATO, evento, login_fallito, login_riuscito,
)
from app.database import get_db
from app.logging_config import maschera_email
from app.rate_limit import limite_accesso
from app.models.user import User
from app.schemas.user import UserLogin, UserOut
from app.schemas.common import RinnovoSessione, TokenResponse, MessageResponse
from app.utils.auth import decode_token, verifica_a_vuoto, verify_password
from app.services.sessioni_sito import token_per, versione_valida
from app.dependencies import get_current_user

router = APIRouter(prefix="/auth", tags=["Admin Auth"])


@router.post("/login", response_model=TokenResponse)
@limite_accesso
async def login(
    request: Request, payload: UserLogin, db: Annotated[AsyncSession, Depends(get_db)]
):
    result = await db.execute(select(User).where(User.email == payload.email))
    user = result.scalar_one_or_none()
    if user is None:
        await verifica_a_vuoto(payload.password)
    if not user or not await verify_password(payload.password, user.password_hash):
        login_fallito(
            email=payload.email,
            motivo="password_errata" if user else "account_inesistente",
        )
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Credenziali non valide")
    if not user.is_active:
        evento(
            LOGIN_BLOCCATO, tipo="staff", id_account=user.id,
            email=maschera_email(user.email), motivo="account_disattivato",
        )
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Account disabilitato")

    login_riuscito(tipo="staff", id_account=user.id, email=user.email)
    return token_per(user)


@router.post("/refresh", response_model=TokenResponse)
async def refresh_token(payload: RinnovoSessione, db: Annotated[AsyncSession, Depends(get_db)]):
    data = decode_token(payload.refresh_token)
    if not data or not data.get("refresh") or data.get("sub") is None:
        evento(TOKEN_RIFIUTATO, motivo="refresh_non_valido", punto="scambio_refresh")
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Refresh token non valido")
    # A client refresh token carries an id from client_accounts; without this
    # check it would be exchanged here for a genuine staff access token.
    if data.get("type") == "client":
        # Un refresh cliente scambiato qui darebbe un access token *staff*
        # buono: è la stessa escalation di sempre, con un giro in più. Se
        # compare nei log non è un incidente, è un tentativo.
        evento(
            TOKEN_RIFIUTATO, logging.WARNING,
            motivo="refresh_cliente_su_scambio_staff", punto="scambio_refresh",
        )
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Refresh token non valido")

    result = await db.execute(select(User).where(User.id == int(data["sub"])))
    user = result.scalar_one_or_none()
    if not user or not user.is_active:
        evento(TOKEN_RIFIUTATO, motivo="utente_assente_o_disattivato", punto="scambio_refresh")
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Utente non trovato")
    if not versione_valida(data, user):
        evento(TOKEN_RIFIUTATO, motivo="sessione_sito_chiusa", punto="scambio_refresh")
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Sessione chiusa")

    return token_per(user)


@router.get("/me", response_model=UserOut)
async def me(current_user: Annotated[User, Depends(get_current_user)]):
    return current_user
