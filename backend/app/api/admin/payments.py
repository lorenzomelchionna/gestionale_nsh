from typing import Annotated, Optional
from datetime import datetime
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from app.database import get_db
from app.models.appointment import Appointment
from app.models.client import Client
from app.models.payment import Payment, PaymentType, incassi_validi
from app.models.user import User
from app.schemas.payment import PaymentCreate, PaymentOut, PaymentReverse
from app.schemas.common import PaginatedResponse
from app.dependencies import require_admin
from app.utils.tempo import istante_da_ingresso
from app.services import operazioni
from app.services.operazioni import CodiceOperazione
from app.services.vendite import collega, rimetti_a_magazzino, scala_venduti

router = APIRouter(prefix="/payments", tags=["Payments"])


@router.get("", response_model=PaginatedResponse[PaymentOut])
async def list_payments(
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(require_admin)],
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    date_from: Optional[datetime] = Query(None),
    date_to: Optional[datetime] = Query(None),
):
    q = select(Payment)
    # Stesso confine di `admin/appointments.py`: `date_from`/`date_to`
    # arrivano da `CashPage.tsx` come mezzanotte a Roma senza fuso, e letti
    # com'sono contro `Payment.date` (un istante) finivano interpretati nel
    # fuso del processo — UTC su Railway.
    if date_from:
        q = q.where(Payment.date >= istante_da_ingresso(date_from))
    if date_to:
        q = q.where(Payment.date <= istante_da_ingresso(date_to))
    total = (await db.execute(select(func.count()).select_from(q.subquery()))).scalar_one()
    result = await db.execute(q.order_by(Payment.date.desc(), Payment.id.desc()).offset((page - 1) * page_size).limit(page_size))
    righe = result.scalars().all()
    # Lo storno può essere fuori dalle date chieste: si cerca a parte.
    stornati = set((await db.execute(
        select(Payment.reverses_payment_id)
        .where(Payment.reverses_payment_id.in_([p.id for p in righe]))
    )).scalars())
    items = [PaymentOut.model_validate(p) for p in righe]
    for i in items:
        i.reversed = i.id in stornati
    return PaginatedResponse(
        items=items,
        total=total, page=page, page_size=page_size, pages=-(-total // page_size),
    )


@router.post("", response_model=PaymentOut, status_code=201)
async def create_payment(
    payload: PaymentCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(require_admin)],
    codice: CodiceOperazione = None,
):
    """Un incasso registrato a mano in Cassa.

    Con `products` è una vendita al banco, senza visita: i prodotti si
    scalano dal magazzino nella stessa transazione, e se uno non basta non
    si registra nemmeno l'incasso. La nota dice cosa è stato venduto, prima
    di quella eventualmente scritta.
    """
    fatto = await operazioni.gia_fatta(db, codice, current_user.id, "incasso")
    if fatto is not None:
        return PaymentOut.model_validate(await db.get_one(Payment, fatto))
    if payload.client_id is not None and await db.get(Client, payload.client_id) is None:
        raise HTTPException(status_code=400, detail="Cliente non trovata")
    if payload.appointment_id is not None:
        await _controlla_visita(db, payload)
    dati = payload.model_dump(exclude={"products"})
    movimenti = []
    if payload.products:
        _, descrizione, movimenti = await scala_venduti(
            db, payload.products, appointment_id=payload.appointment_id,
            nota="Vendita in Cassa",
        )
        scritta = (payload.notes or "").strip()
        dati["notes"] = (f"{descrizione} — {scritta}" if scritta else descrizione)[:500]
    payment = Payment(**dati, created_by_id=current_user.id)
    db.add(payment)
    await collega(db, payment, movimenti)
    await db.flush()
    await db.refresh(payment)
    await operazioni.ricorda(db, codice, payment.id)
    return PaymentOut.model_validate(payment)


async def _controlla_visita(db: AsyncSession, payload: PaymentCreate) -> None:
    """Come all'«Incassa»: i servizi di una visita non si incassano due volte."""
    # Bloccata, o un «Incassa» nello stesso istante passerebbe insieme a questo.
    visita = (await db.execute(
        select(Appointment.id).where(Appointment.id == payload.appointment_id).with_for_update()
    )).scalar_one_or_none()
    if visita is None:
        raise HTTPException(status_code=400, detail="Appuntamento non trovato")
    if payload.type != PaymentType.service:
        return
    pagamenti = (await db.execute(
        select(Payment).where(Payment.appointment_id == payload.appointment_id)
    )).scalars().all()
    if incassi_validi(pagamenti, PaymentType.service):
        raise HTTPException(status_code=409, detail="Questo appuntamento è già incassato.")


@router.post("/{payment_id}/reverse", response_model=PaymentOut, status_code=201)
async def reverse_payment(
    payment_id: int,
    payload: PaymentReverse,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(require_admin)],
):
    """Storna un incasso sbagliato: una riga uguale e contraria, col motivo.

    La data è quella di oggi, come in una cassa vera: il giorno già chiuso
    resta com'era. I prodotti venduti tornano a magazzino, e la visita si può
    incassare di nuovo.

    I buoni regalo no: stornare la vendita lascerebbe in giro un credito
    spendibile e mai pagato. Si annulla il buono, che fa le due cose insieme.
    """
    # Bloccato: due clic insieme vedrebbero entrambi «non ancora stornato».
    p = (await db.execute(
        select(Payment).where(Payment.id == payment_id).with_for_update()
    )).scalar_one_or_none()
    if p is None:
        raise HTTPException(status_code=404, detail="Incasso non trovato")
    if p.type == PaymentType.gift_card:
        raise HTTPException(
            status_code=400,
            detail="È un buono regalo: si annulla dalla pagina Buoni regalo, col rimborso.",
        )
    if p.reverses_payment_id is not None or p.amount < 0:
        raise HTTPException(status_code=400, detail="Uno storno non si può stornare: registra di nuovo l'incasso.")
    if (await db.execute(
        select(Payment.id).where(Payment.reverses_payment_id == p.id)
    )).scalar_one_or_none() is not None:
        raise HTTPException(status_code=409, detail="Questo incasso è già stato stornato.")

    storno = Payment(
        client_id=p.client_id,
        appointment_id=p.appointment_id,
        amount=-p.amount,
        method=p.method,
        type=p.type,
        cash_amount=None if p.cash_amount is None else -p.cash_amount,
        card_amount=None if p.card_amount is None else -p.card_amount,
        notes=f"Storno: {payload.reason}",
        reverses_payment_id=p.id,
        created_by_id=current_user.id,
    )
    db.add(storno)
    await db.flush()
    await rimetti_a_magazzino(db, p, storno)
    await db.flush()
    await db.refresh(storno)
    return PaymentOut.model_validate(storno)
