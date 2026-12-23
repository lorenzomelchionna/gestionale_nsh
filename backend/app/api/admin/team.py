"""
Staff logins.

Until now accounts could only be created by the seed script or by hand on the
database. This lets the admin manage them from the app, and lets anyone change
their own password without a manual intervention.

Two invariants are enforced here, because breaking either one locks the salon
out of its own management area:
  - the last active admin cannot be deactivated or demoted;
  - nobody can deactivate or demote themselves.
"""
from typing import Annotated, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import RESET_ESEGUITO, STAFF_MODIFICATO, evento
from app.database import get_db
from app.logging_config import maschera_email
from app.dependencies import get_current_user, require_admin, sessione_corrente
from app.models.client import ClientAccount
from app.models.collaborator import Collaborator
from app.models.user import User, UserRole
from app.schemas.user import (
    PasswordChange, PasswordReset, UserCreate, UserUpdate, UserWithCollaborator,
)
from app.schemas.app import IdRiga, SessioneOut
from app.rate_limit import limiter
from app.schemas.common import TokenResponse
from app.services import cambio_password, sessioni_app
from app.utils.auth import hash_password
from app.utils.modifica import applica

router = APIRouter(prefix="/team", tags=["Team"])


async def _decorate(db: AsyncSession, user: User) -> UserWithCollaborator:
    """Attach the calendar profile this login belongs to, if any."""
    out = UserWithCollaborator.model_validate(user)
    collab = (await db.execute(
        select(Collaborator).where(Collaborator.user_id == user.id)
    )).scalar_one_or_none()
    if collab:
        out.collaborator_id = collab.id
        out.collaborator_name = f"{collab.first_name} {collab.last_name}".strip()
    return out


async def _other_active_admins(db: AsyncSession, excluding: int) -> int:
    """Le righe degli admin restano bloccate fino al commit: due che si
    disattivano a vicenda nello stesso momento vedrebbero ognuno l'altro ancora
    attivo, e il salone resterebbe senza nessuno."""
    ids = (await db.execute(
        select(User.id)
        .where(User.role == UserRole.admin, User.is_active == True)  # noqa: E712
        .order_by(User.id)
        .with_for_update()
    )).scalars().all()
    return len([i for i in ids if i != excluding])


async def _email_free(db: AsyncSession, email: str, excluding: Optional[int] = None) -> None:
    """Refuse an address already in use.

    Staff and clients sign in from the same screen, so one address cannot mean
    two accounts — the login would have to guess which one was meant.
    """
    q = select(User.id).where(User.email == email)
    if excluding is not None:
        q = q.where(User.id != excluding)
    if (await db.execute(q)).first():
        raise HTTPException(status_code=400, detail="Email già usata da un altro account")
    if (await db.execute(
        select(ClientAccount.id).where(ClientAccount.email == email)
    )).first():
        raise HTTPException(
            status_code=400,
            detail="Email già usata da un account cliente del portale prenotazioni",
        )


async def _load(db: AsyncSession, user_id: int) -> User:
    user = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="Utente non trovato")
    return user


@router.get("", response_model=List[UserWithCollaborator])
async def list_team(
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(require_admin)],
):
    users = (await db.execute(select(User).order_by(User.id))).scalars().all()
    return [await _decorate(db, u) for u in users]


@router.post("", response_model=UserWithCollaborator, status_code=status.HTTP_201_CREATED)
async def create_member(
    payload: UserCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(require_admin)],
):
    await _email_free(db, payload.email)

    user = User(
        email=payload.email,
        password_hash=await hash_password(payload.password),
        role=payload.role,
    )
    db.add(user)
    await db.flush()

    if payload.collaborator_id is not None:
        collab = (await db.execute(
            select(Collaborator).where(Collaborator.id == payload.collaborator_id)
        )).scalar_one_or_none()
        if not collab:
            raise HTTPException(status_code=400, detail="Collaboratore non trovato")
        if collab.user_id is not None and collab.user_id != user.id:
            raise HTTPException(
                status_code=400, detail="Questo collaboratore ha già un accesso collegato"
            )
        collab.user_id = user.id

    await db.flush()
    evento(
        STAFF_MODIFICATO, azione="creato", id_account=user.id,
        email=maschera_email(user.email), ruolo=user.role.value,
    )
    return await _decorate(db, user)


@router.put("/{user_id}", response_model=UserWithCollaborator)
async def update_member(
    user_id: int,
    payload: UserUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(require_admin)],
):
    user = await _load(db, user_id)
    data = payload.model_dump(exclude_unset=True)

    if user.id == current_user.id:
        if data.get("is_active") is False:
            raise HTTPException(
                status_code=400, detail="Non puoi disattivare il tuo stesso accesso"
            )
        if data.get("role") == UserRole.collaborator:
            raise HTTPException(
                status_code=400, detail="Non puoi togliere a te stesso i permessi di admin"
            )

    # Losing the last admin would leave nobody able to manage the salon.
    losing_admin = (
        user.role == UserRole.admin
        and (data.get("is_active") is False or data.get("role") == UserRole.collaborator)
    )
    if losing_admin and await _other_active_admins(db, excluding=user.id) == 0:
        raise HTTPException(
            status_code=400, detail="Deve restare almeno un amministratore attivo"
        )

    if data.get("email") and data["email"] != user.email:
        await _email_free(db, data["email"], excluding=user.id)

    applica(user, data)
    await db.flush()
    evento(
        STAFF_MODIFICATO, azione="modificato", id_account=user.id,
        campi=sorted(data), ruolo=user.role.value, attivo=user.is_active,
    )
    if not user.is_active:
        # Le richieste le rifiuta già il controllo su `is_active`. Chiuderle
        # serve a non farle riaprire da sole il giorno che torna attivo.
        await sessioni_app.chiudi_tutte(db, user, "account_disattivato")
        await db.commit()
    return await _decorate(db, user)


@router.post("/{user_id}/reset-password", status_code=status.HTTP_204_NO_CONTENT)
async def reset_password(
    user_id: int,
    payload: PasswordReset,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(require_admin)],
):
    """Admin sets someone else's password, e.g. after they forget it."""
    user = await _load(db, user_id)
    user.password_hash = await hash_password(payload.new_password)
    await sessioni_app.chiudi_tutte(db, user, "password_cambiata")
    # Prima di rispondere: il commit di `get_db` arriva dopo, e «fatto» deve
    # voler dire che quel telefono è già fuori.
    await db.commit()
    evento(
        RESET_ESEGUITO, tipo="staff", id_account=user.id,
        email=maschera_email(user.email), esito="ok", via="admin",
    )


@router.post("/me/password", response_model=Optional[TokenResponse])
@limiter.limit("10/minute;30/hour")
async def change_own_password(
    request: Request,
    payload: PasswordChange,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
):
    """Any staff member changes their own password.

    Every other browser and phone is signed out; the caller gets new tokens
    and stays in.
    """
    esito = await cambio_password.cambia(
        db, current_user, payload.current_password, payload.new_password,
        questa=sessione_corrente.get(),
    )
    evento(
        RESET_ESEGUITO, tipo="staff", id_account=current_user.id,
        email=maschera_email(current_user.email), esito="ok", via="impostazioni",
    )
    return esito


@router.get("/{user_id}/app-sessions", response_model=List[SessioneOut])
async def list_app_sessions(
    user_id: IdRiga,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(require_admin)],
):
    """I telefoni su cui questa persona è entrata con l'app."""
    return await sessioni_app.elenco(db, await _load(db, user_id))


@router.delete("/{user_id}/app-sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
async def close_app_session(
    user_id: IdRiga,
    session_id: IdRiga,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(require_admin)],
):
    """Scollega un telefono, per esempio perso. Vale dalla richiesta dopo."""
    if not await sessioni_app.chiudi_una(
        db, await _load(db, user_id), session_id, "chiusa_da_admin"
    ):
        raise HTTPException(status_code=404, detail="Questo telefono è già stato scollegato.")
    await db.commit()
