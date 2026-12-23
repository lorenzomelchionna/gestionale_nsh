"""Admin messaging: send custom messages to filtered subsets of clients."""
import logging
from datetime import datetime, timedelta, timezone
from typing import Optional, Literal
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import select, and_, extract, or_
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.dependencies import require_admin
from app.models.client import Client, scheda_in_uso
from app.models.appointment import Appointment, AppointmentStatus
from app.models.booking_config import BookingConfig
from app.models.invio_massa import InvioMassa
from app.models.payment import Payment
from app.models.product import ProductMovement, MovementType
from app.models.user import User
from app.services import invii
from app.utils.tempo import oggi_salone, SALONE

router = APIRouter(prefix="/messaging", tags=["messaging"])

log = logging.getLogger("nsh.attivita")


# ── Schemas ───────────────────────────────────────────────────────

FilterType = Literal["all", "product_buyers", "inactive", "birthday_month"]
ChannelType = Literal["email", "whatsapp", "both"]


class MessageFilter(BaseModel):
    type: FilterType = "all"
    product_id: Optional[int] = None       # used when type == "product_buyers"
    inactive_days: Optional[int] = None    # used when type == "inactive"
    birthday_month: Optional[int] = None   # 1-12, used when type == "birthday_month"


class SendMessageRequest(BaseModel):
    subject: str
    body: str
    filter: MessageFilter = MessageFilter()
    channel: ChannelType = "both"          # email | whatsapp | both
    # Lo stesso messaggio allo stesso gruppo, entro un giorno: solo se lo si
    # chiede di nuovo apposta.
    ripeti: bool = False


class RecipientOut(BaseModel):
    id: int
    first_name: str
    last_name: str
    email: Optional[str]
    phone: Optional[str]


class PreviewResponse(BaseModel):
    count: int
    recipients: list[RecipientOut]
    # Quante ne raggiunge il canale scelto. `count` conta anche chi non ha
    # lasciato né email né telefono.
    via_email: int = 0
    via_whatsapp: int = 0
    raggiungibili: int = 0


class InvioOut(BaseModel):
    """Un invio e a che punto è. `incerti`: interrotti mentre partivano."""
    id: int
    creato_il: datetime
    canale: ChannelType
    oggetto: str
    testo: str
    in_corso: bool
    totale: int
    da_inviare: int
    inviati: int
    saltati: int
    errori: int
    incerti: int
    email: int
    whatsapp: int


# ── Helpers ───────────────────────────────────────────────────────

async def _resolve_recipients(db: AsyncSession, f: MessageFilter) -> list[Client]:
    """Return the list of active clients matching the given filter."""
    base = select(Client).where(scheda_in_uso())

    if f.type == "all":
        result = await db.execute(base)
        return list(result.scalars().all())

    if f.type == "product_buyers":
        if not f.product_id:
            return []
        # Chi l'ha comprato a una visita o al banco. La vendita stornata non
        # conta: il prodotto non l'ha portato a casa.
        stornati = select(Payment.reverses_payment_id).where(Payment.reverses_payment_id.isnot(None))
        vendite = (
            select(Appointment.client_id, Payment.client_id)
            .select_from(ProductMovement)
            .outerjoin(Appointment, Appointment.id == ProductMovement.appointment_id)
            .outerjoin(Payment, Payment.id == ProductMovement.payment_id)
            .where(
                ProductMovement.product_id == f.product_id,
                ProductMovement.type == MovementType.sale,
                or_(ProductMovement.payment_id.is_(None), ProductMovement.payment_id.not_in(stornati)),
            )
        )
        chi = {c for riga in (await db.execute(vendite)).all() for c in riga if c is not None}
        result = await db.execute(base.where(Client.id.in_(chi)))
        return list(result.scalars().all())

    if f.type == "inactive":
        cutoff = datetime.now(timezone.utc) - timedelta(days=f.inactive_days or 90)
        # Uno annullato o rifiutato non è una visita: chi non viene da un anno
        # resta inattiva anche se dieci giorni fa ha prenotato e disdetto.
        visite = select(Appointment.client_id).where(
            Appointment.status.not_in([AppointmentStatus.cancelled, AppointmentStatus.rejected])
        )
        result = await db.execute(base.where(
            Client.id.not_in(visite.where(Appointment.start_time >= cutoff)),
            # Mai venuta, e segnata da poco: «ci manchi» non ha senso.
            or_(Client.created_at < cutoff, Client.id.in_(visite)),
        ))
        return list(result.scalars().all())

    if f.type == "birthday_month":
        month = f.birthday_month
        if not month or month < 1 or month > 12:
            return []
        result = await db.execute(
            base.where(
                and_(
                    Client.birth_date.isnot(None),
                    extract("month", Client.birth_date) == month,
                )
            )
        )
        return list(result.scalars().all())

    return []


# ── Endpoints ─────────────────────────────────────────────────────

@router.post("/preview", response_model=PreviewResponse)
async def preview_message(
    payload: SendMessageRequest,
    db: AsyncSession = Depends(get_db),
    _=Depends(require_admin),
):
    """Return the list of clients who would receive this message."""
    clients = await _resolve_recipients(db, payload.filter)
    cfg = (await db.execute(select(BookingConfig).limit(1))).scalar_one_or_none()
    # Le stesse regole di chi spedisce (`notifications._personalizzato`).
    email = {c.id for c in clients if payload.channel != "whatsapp" and c.email}
    whatsapp = {
        c.id for c in clients
        if payload.channel != "email" and cfg and cfg.whatsapp_enabled and c.phone
    }
    return PreviewResponse(
        count=len(clients),
        via_email=len(email),
        via_whatsapp=len(whatsapp),
        raggiungibili=len(email | whatsapp),
        recipients=[
            RecipientOut(
                id=c.id,
                first_name=c.first_name,
                last_name=c.last_name,
                email=c.email,
                phone=c.phone,
            )
            for c in clients
        ],
    )


def _trigger_invio(invio_id: int) -> None:
    """Passa l'invio al worker. Se Redis non risponde resta registrato, e lo
    riprende `riprendi_invii` entro una ventina di minuti."""
    try:
        from app.tasks.reminders import lavora_invio
        lavora_invio.delay(invio_id)
    except Exception:
        log.exception("invio di massa non accodato", extra={"id_invio": invio_id})


async def _in_uscita(db: AsyncSession, elenco: list[InvioMassa]) -> list[InvioOut]:
    conti = await invii.conteggi(db, [i.id for i in elenco])
    fuori = []
    for i in elenco:
        c = dict(conti.get(i.id) or dict.fromkeys(
            ("totale", "da_inviare", "in_invio", "inviati", "saltati", "errori", "email", "whatsapp"), 0
        ))
        in_corso = i.stato == "in_corso"
        in_invio = c.pop("in_invio")
        fuori.append(InvioOut(
            id=i.id, creato_il=i.creato_il, canale=i.canale, oggetto=i.oggetto, testo=i.testo,
            in_corso=in_corso, incerti=0 if in_corso else in_invio, **c,
        ))
    return fuori


@router.post("/send", response_model=InvioOut, status_code=status.HTTP_202_ACCEPTED)
async def send_message(
    payload: SendMessageRequest,
    dopo: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    """Registra l'invio e lo passa al worker: a che punto è lo dice `GET /invii`."""
    if not payload.body.strip():
        raise HTTPException(status_code=422, detail="Scrivi il testo del messaggio")
    if payload.channel != "whatsapp" and not payload.subject.strip():
        raise HTTPException(status_code=422, detail="Scrivi l'oggetto dell'email")
    clients = await _resolve_recipients(db, payload.filter)
    if not clients:
        raise HTTPException(status_code=400, detail="Nessuna cliente corrisponde a questa scelta")

    try:
        invio = await invii.crea(
            db, user_id=current_user.id, canale=payload.channel, oggetto=payload.subject,
            testo=payload.body, filtro=payload.filter.model_dump(),
            client_ids=[c.id for c in clients], ripeti=payload.ripeti,
        )
    except invii.GiaInviato as e:
        quando = e.invio.creato_il.astimezone(SALONE)
        giorno = "oggi" if quando.date() == oggi_salone() else "ieri"
        raise HTTPException(
            status_code=409,
            detail=f"Questo messaggio è già partito {giorno} alle {quando:%H:%M}, per lo stesso gruppo.",
        )
    # Prima il commit, poi il worker, che legge dalla sua transazione.
    await db.commit()
    dopo.add_task(_trigger_invio, invio.id)
    return (await _in_uscita(db, [invio]))[0]


@router.get("/invii", response_model=list[InvioOut])
async def list_sends(
    db: AsyncSession = Depends(get_db),
    _=Depends(require_admin),
):
    """Gli ultimi invii, dal più recente, con quante clienti hanno raggiunto."""
    return await _in_uscita(db, await invii.ultimi(db))
