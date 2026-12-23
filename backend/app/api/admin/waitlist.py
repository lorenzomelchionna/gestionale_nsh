"""Admin endpoints for the waitlist."""
from typing import Annotated, List, Optional
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from sqlalchemy.orm import selectinload
from app.database import get_db
from app.models.waitlist import WaitlistEntry, WaitlistStatus
from app.models.client import Client
from app.models.collaborator import Collaborator
from app.models.service import Service
from app.schemas.waitlist import (
    AvvisoPosto, WaitlistAvvisata, WaitlistCreate, WaitlistOutWithNames,
)
from app.schemas.common import MessageResponse
from app.dependencies import require_admin
from app.services import lista_attesa
from app.utils.notifications import notify_waitlist

router = APIRouter(prefix="/waitlist", tags=["Waitlist"])


async def _carica(db: AsyncSession, entry_id: int, blocca: bool = False) -> WaitlistEntry:
    if blocca:
        await db.execute(
            select(WaitlistEntry.id).where(WaitlistEntry.id == entry_id).with_for_update()
        )
    entry = (await db.execute(
        select(WaitlistEntry)
        .options(
            selectinload(WaitlistEntry.client),
            selectinload(WaitlistEntry.service),
            selectinload(WaitlistEntry.collaborator),
        )
        .where(WaitlistEntry.id == entry_id)
    )).scalar_one_or_none()
    if not entry:
        raise HTTPException(status_code=404, detail="Iscrizione non trovata")
    return entry


@router.get("", response_model=List[WaitlistOutWithNames])
async def list_waitlist(
    db: Annotated[AsyncSession, Depends(get_db)],
    _: Annotated[None, Depends(require_admin)],
    status_filter: Optional[WaitlistStatus] = Query(None, alias="status"),
):
    q = (
        select(WaitlistEntry)
        .options(
            selectinload(WaitlistEntry.client),
            selectinload(WaitlistEntry.service),
            selectinload(WaitlistEntry.collaborator),
        )
        .order_by(WaitlistEntry.created_at)
    )
    if status_filter:
        q = q.where(WaitlistEntry.status == status_filter)
    result = await db.execute(q)
    entries = result.scalars().all()
    return [WaitlistOutWithNames.da(e) for e in entries]


@router.post("", response_model=WaitlistOutWithNames, status_code=status.HTTP_201_CREATED)
async def create_waitlist_entry(
    payload: WaitlistCreate,
    client_id: int = Query(...),
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_admin),
):
    """Admin aggiunge un cliente alla lista d'attesa."""
    client = await db.get(Client, client_id)
    if not client or not client.is_active:
        raise HTTPException(status_code=404, detail="Cliente non trovato")
    service = await db.get(Service, payload.service_id)
    if not service or not service.is_active:
        raise HTTPException(status_code=404, detail="Servizio non trovato")
    if payload.collaborator_id:
        collab = await db.get(Collaborator, payload.collaborator_id)
        if not collab or not collab.is_active:
            raise HTTPException(status_code=404, detail="Collaboratore non trovato")
    return WaitlistOutWithNames.da(await lista_attesa.iscrivi(
        db, client_id=client_id, **payload.model_dump(),
        doppione=f"{client.first_name} è già in lista d'attesa per questo servizio",
    ))


@router.post("/{entry_id}/notify", response_model=WaitlistAvvisata)
async def notify_client(
    entry_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    _: Annotated[None, Depends(require_admin)],
    payload: Optional[AvvisoPosto] = None,
):
    """Avvisa la cliente che si è liberato un posto, e lo segna.

    Dentro la richiesta e non in coda: chi preme «Avvisa» deve sapere subito se
    il messaggio è partito o se va chiamata. Si può ripetere, per un altro posto.
    """
    payload = payload or AvvisoPosto()
    entry = await _carica(db, entry_id, blocca=True)
    if entry.status not in lista_attesa.APERTE:
        raise HTTPException(status_code=400, detail="Questa iscrizione è già chiusa")

    via: list[str] = []
    if not payload.solo_segna:
        via = await notify_waitlist(db, entry, (payload.testo or "").strip())
        if not via:
            raise HTTPException(
                status_code=409,
                detail="L'avviso non è partito: chiamala, poi segnala come avvisata.",
            )
    entry.status = WaitlistStatus.notified
    entry.notified_at = datetime.now(timezone.utc)
    return WaitlistAvvisata(**WaitlistOutWithNames.da(entry).model_dump(), via=via)


@router.patch("/{entry_id}/fulfil", response_model=WaitlistOutWithNames)
async def fulfil_entry(
    entry_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    _: Annotated[None, Depends(require_admin)],
):
    """Segna l'iscrizione come soddisfatta (cliente ha prenotato)."""
    entry = await _carica(db, entry_id, blocca=True)
    entry.status = WaitlistStatus.fulfilled
    return WaitlistOutWithNames.da(entry)


@router.delete("/{entry_id}", response_model=MessageResponse)
async def delete_waitlist_entry(
    entry_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    _: Annotated[None, Depends(require_admin)],
):
    await db.delete(await _carica(db, entry_id))
    return MessageResponse(message="Iscrizione rimossa")
