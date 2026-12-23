"""Chi comincia a registrarsi e non finisce, o chiede un codice e non prenota.

Restavano nel database per sempre nome, email, telefono e data di nascita —
magari scritti da qualcun altro al posto suo. Dopo un mese si cancellano.
"""
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import and_, delete, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.appointment import Appointment
from app.models.client import Client, ClientAccount
from app.models.gift_card import GiftCard
from app.models.guest_phone_code import GuestPhoneCode
from app.models.payment import Payment
from app.models.waitlist import WaitlistEntry

GIORNI = 30


async def pulisci(db: AsyncSession, adesso: Optional[datetime] = None) -> dict[str, int]:
    limite = (adesso or datetime.now(timezone.utc)) - timedelta(days=GIORNI)

    # Una scheda nata con la registrazione e mai usata dal salone. Quella che
    # c'era già, adottata confermando l'email, resta: si stacca e basta.
    usata = or_(*(
        exists().where(colonna == Client.id)
        for colonna in (
            Appointment.client_id, Payment.client_id, GiftCard.purchaser_client_id,
            WaitlistEntry.client_id,
        )
    ))
    abbandonati = (await db.execute(
        select(ClientAccount.id, Client.id, and_(
            Client.created_at - ClientAccount.created_at < timedelta(minutes=1),
            Client.created_at >= ClientAccount.created_at,
            func.coalesce(Client.notes, "") == "",
            ~usata,
        ))
        .outerjoin(Client, Client.account_id == ClientAccount.id)
        .where(
            or_(ClientAccount.email_verified.is_(False), ClientAccount.phone_verified.is_(False)),
            ClientAccount.created_at < limite,
            # Chi ha un codice ancora buono ci sta provando adesso.
            func.coalesce(ClientAccount.verification_expires, limite) <= limite,
            func.coalesce(ClientAccount.phone_verification_expires, limite) <= limite,
        )
    )).all()
    schede = [scheda for _, scheda, sua in abbandonati if scheda is not None and sua]
    if schede:
        await db.execute(delete(Client).where(Client.id.in_(schede)))
    account = {a for a, _, _ in abbandonati}
    if account:
        await db.execute(delete(ClientAccount).where(ClientAccount.id.in_(account)))

    codici = await db.execute(delete(GuestPhoneCode).where(
        GuestPhoneCode.created_at < limite,
        func.coalesce(GuestPhoneCode.last_sent_at, limite) <= limite,
    ))
    await db.flush()
    return {"account_cancellati": len(account), "schede_cancellate": len(schede), "righe_cancellate": codici.rowcount}
