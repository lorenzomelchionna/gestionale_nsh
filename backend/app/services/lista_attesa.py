"""La lista d'attesa: chi vuole un servizio e non ha trovato posto.

Ci si iscrive dal portale o ci pensa il salone. Quando si libera un posto il
salone avvisa la cliente da lì, e l'iscrizione si chiude da sola appena lei ha
un appuntamento confermato per quel servizio.
"""
from datetime import date
from typing import Optional, Sequence

from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.client import Client
from app.models.waitlist import WaitlistEntry, WaitlistStatus
from app.utils.tempo import oggi_salone

APERTE = (WaitlistStatus.waiting, WaitlistStatus.notified)
MAX_APERTE = 10


async def iscrivi(
    db: AsyncSession, *, client_id: int, service_id: int, collaborator_id: Optional[int],
    preferred_date: Optional[date], notes: Optional[str], doppione: str,
) -> WaitlistEntry:
    """`doppione` è cosa dire se c'è già: alla cliente e al salone si parla
    in modo diverso."""
    if preferred_date is not None and preferred_date < oggi_salone():
        raise HTTPException(status_code=400, detail="Il giorno preferito è già passato")
    # La scheda bloccata: due iscrizioni insieme non si vedrebbero.
    await db.execute(
        select(Client.id).where(Client.id == client_id).with_for_update(key_share=True)
    )
    servizi = (await db.execute(
        select(WaitlistEntry.service_id)
        .where(WaitlistEntry.client_id == client_id, WaitlistEntry.status.in_(APERTE))
    )).scalars().all()
    if service_id in servizi:
        raise HTTPException(status_code=409, detail=doppione)
    if len(servizi) >= MAX_APERTE:
        raise HTTPException(status_code=409, detail="Troppe iscrizioni aperte nella lista d'attesa")
    iscrizione = WaitlistEntry(
        client_id=client_id, service_id=service_id, collaborator_id=collaborator_id,
        preferred_date=preferred_date, notes=(notes or "").strip() or None,
        status=WaitlistStatus.waiting,
    )
    db.add(iscrizione)
    await db.flush()
    await db.refresh(iscrizione, ["client", "service", "collaborator", "created_at"])
    return iscrizione


async def soddisfa(db: AsyncSession, client_id: int, service_ids: Sequence[int]) -> None:
    """Ha un appuntamento per quei servizi: non aspetta più."""
    await db.execute(
        update(WaitlistEntry)
        .where(
            WaitlistEntry.client_id == client_id,
            WaitlistEntry.service_id.in_(service_ids),
            WaitlistEntry.status.in_(APERTE),
        )
        .values(status=WaitlistStatus.fulfilled)
    )
