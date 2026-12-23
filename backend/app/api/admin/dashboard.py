from typing import Annotated, Literal
from datetime import datetime, date, time, timedelta, timezone
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, and_, extract
from app.database import get_db
from app.models.appointment import Appointment, AppointmentStatus
from app.models.payment import Payment, PaymentMethod, PaymentType
from app.models.expense import Expense
from app.models.user import User
from app.dependencies import require_admin
from app.utils.tempo import adesso, colonna_ora_salone, istante, ora_salone

router = APIRouter(prefix="/dashboard", tags=["Dashboard"])


def estremi_periodo(period: str, rif: date) -> tuple[date, date]:
    """Primo e ultimo giorno del giorno, della settimana (lunedì–domenica),
    del mese o dell'anno che contiene `rif`."""
    if period == "today":
        return rif, rif
    if period == "week":
        lunedi = rif - timedelta(days=rif.weekday())
        return lunedi, lunedi + timedelta(days=6)
    if period == "month":
        primo = rif.replace(day=1)
        dopo = (primo + timedelta(days=32)).replace(day=1)
        return primo, dopo - timedelta(days=1)
    return rif.replace(month=1, day=1), rif.replace(month=12, day=31)


class RiepilogoOut(BaseModel):
    """`GET /dashboard/stats`. Scritto per esteso perché lo legge anche l'app."""

    period: Literal["today", "week", "month", "year"]
    dal: date
    al: date
    in_corso: bool
    total_revenue: float
    cash_revenue: float
    card_revenue: float
    service_revenue: float
    product_revenue: float
    # Buoni regalo venduti, al netto dei rimborsi.
    gift_card_revenue: float
    total_expenses: float
    net_margin: float
    appointment_count: int
    pending_appointments: int


@router.get("/stats", response_model=RiepilogoOut)
async def get_stats(
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(require_admin)],
    # `pattern` e non `regex`: stesso significato, ma `regex` è deprecato da
    # Pydantic v2 e FastAPI lo rimuoverà. Il vincolo non cambia.
    period: str = Query("today", pattern="^(today|week|month|year)$"),
    # Un giorno qualunque del periodo da mostrare: il giorno, la settimana,
    # il mese o l'anno che lo contiene. Senza, quello di oggi. Dal 2026-12-14:
    # prima la dashboard sapeva mostrare solo il periodo in corso.
    data: date | None = Query(None),
):
    # `oggi_salone()` e non `date.today()`/`datetime.now(timezone.utc).date()`:
    # il giorno di calendario del salone, non quello del processo. Sbagliavano
    # entrambi fra mezzanotte e l'alba, quando a Roma è già domani (o ancora
    # oggi) ma in UTC no — un incasso delle 01:00 spariva dal riepilogo
    # "oggi" e ricompariva in quello di ieri, che nessuno riapre più.
    now = adesso()
    oggi = ora_salone(now).date()
    rif = data or oggi
    if rif > oggi:
        raise HTTPException(status_code=400, detail="Il periodo non è ancora cominciato")
    giorno_da, fine_periodo = estremi_periodo(period, rif)

    if fine_periodo < oggi:
        # Un periodo passato: tutto, fino all'ultimo giorno compreso.
        giorno_a = fine_periodo
        end = istante(giorno_a + timedelta(days=1), time.min)
    else:
        # Il periodo in corso: fino a stasera, comprese le ore che mancano.
        # Lo stesso per tutti — con «fino ad adesso» per settimana e mese, di
        # mattina «Oggi» contava più appuntamenti della «Settimana» — e per il
        # grafico dell'anno. Un dato di domani non è ancora successo.
        giorno_a = oggi
        end = istante(oggi + timedelta(days=1), time.min)

    start = istante(giorno_da, time.min)

    # Payments in period
    pay_result = await db.execute(
        select(Payment).where(and_(Payment.date >= start, Payment.date < end))
    )
    payments = pay_result.scalars().all()

    total_revenue = sum(float(p.amount) for p in payments)
    # Un incasso misto vale per ognuna delle sue due parti.
    cash_revenue = sum(
        float(p.amount if p.method == PaymentMethod.cash else p.cash_amount or 0) for p in payments
    )
    card_revenue = sum(
        float(p.amount if p.method == PaymentMethod.card else p.card_amount or 0) for p in payments
    )
    service_revenue = sum(float(p.amount) for p in payments if p.type == PaymentType.service)
    product_revenue = sum(float(p.amount) for p in payments if p.type == PaymentType.product)
    gift_card_revenue = sum(float(p.amount) for p in payments if p.type == PaymentType.gift_card)

    # Expenses in period. `Expense.date` è una colonna `Date` senza fuso — il
    # giorno del salone in cui la spesa è stata registrata — quindi si
    # confronta con le date del salone direttamente, non con `.date()` di un
    # istante UTC: quella derivazione è lo stesso difetto un'altra volta.
    exp_result = await db.execute(
        select(func.sum(Expense.amount)).where(
            and_(Expense.date >= giorno_da, Expense.date <= giorno_a)
        )
    )
    total_expenses = float(exp_result.scalar_one() or 0)

    # Appointment counts
    appt_result = await db.execute(
        select(func.count()).select_from(Appointment).where(
            and_(
                Appointment.start_time >= start,
                Appointment.start_time < end,
                Appointment.status.in_([AppointmentStatus.confirmed, AppointmentStatus.completed])
            )
        )
    )
    appointment_count = appt_result.scalar_one()

    # Pending count
    pending_result = await db.execute(
        select(func.count()).select_from(Appointment).where(
            Appointment.status == AppointmentStatus.pending
        )
    )
    pending_count = pending_result.scalar_one()

    return {
        "period": period,
        # Gli estremi veri del periodo, per l'intestazione della pagina.
        "dal": giorno_da.isoformat(),
        "al": fine_periodo.isoformat(),
        "in_corso": fine_periodo >= oggi,
        "total_revenue": total_revenue,
        "cash_revenue": cash_revenue,
        "card_revenue": card_revenue,
        "service_revenue": service_revenue,
        "product_revenue": product_revenue,
        "gift_card_revenue": gift_card_revenue,
        "total_expenses": total_expenses,
        "net_margin": total_revenue - total_expenses,
        "appointment_count": appointment_count,
        "pending_appointments": pending_count,
    }


@router.get("/revenue-chart")
async def revenue_chart(
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(require_admin)],
    days: int = Query(30, ge=7, le=365),
    # Ultimo giorno del grafico, compreso: per un periodo passato i 30 giorni
    # che finiscono lì. Senza, fino ad adesso, come sempre.
    fino_al: date | None = Query(None),
):
    """Daily revenue for the last N days."""
    if fino_al is None:
        end = datetime.now(timezone.utc)
        start = end - timedelta(days=days)
    else:
        end = istante(fino_al + timedelta(days=1), time.min)
        start = istante(fino_al - timedelta(days=days - 1), time.min)

    # `func.date()` su una colonna `timestamptz` taglia usando il `TimeZone`
    # di *sessione* del database — UTC su Railway — non quello del salone:
    # un incasso delle 01:00 a Roma finiva raggruppato nel giorno prima.
    # `colonna_ora_salone` converte esplicitamente prima del taglio, quindi
    # non dipende da quella variabile. `start`/`end` restano istanti veri:
    # qui non c'è un giorno di calendario da indovinare, solo "da N giorni
    # fa a adesso".
    giorno = colonna_ora_salone(Payment.date)
    result = await db.execute(
        select(
            func.date(giorno).label("day"),
            func.sum(Payment.amount).label("total"),
        )
        .where(and_(Payment.date >= start, Payment.date < end))
        .group_by(func.date(giorno))
        .order_by(func.date(giorno))
    )
    rows = result.all()
    return [{"date": str(r.day), "total": float(r.total)} for r in rows]


@router.get("/yearly-chart")
async def yearly_chart(
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(require_admin)],
    year: int = Query(default=None),
):
    """Monthly revenue, expenses and appointment count for a given year."""
    # L'anno di default è quello del salone, non quello UTC: cambia solo
    # negli ultimi secondi del 31 dicembre e nei primi del 1° gennaio, ma è
    # lo stesso meccanismo di tutto il resto di questa funzione.
    target_year = year or ora_salone(adesso()).year
    # Fino a stasera, come `get_stats`: gli appuntamenti e le spese di domani
    # nel grafico e non nel riquadro facevano due totali diversi in una pagina.
    oggi = ora_salone(adesso()).date()
    domani = istante(oggi + timedelta(days=1), time.min)

    # Come in `revenue_chart`: `extract()` su una colonna `timestamptz` usa
    # il `TimeZone` di sessione (UTC), non il fuso del salone.
    pagamento_ora_salone = colonna_ora_salone(Payment.date)
    appuntamento_ora_salone = colonna_ora_salone(Appointment.start_time)

    # Monthly revenue
    rev_result = await db.execute(
        select(
            extract("month", pagamento_ora_salone).label("month"),
            func.sum(Payment.amount).label("revenue"),
        )
        .where(extract("year", pagamento_ora_salone) == target_year)
        .group_by(extract("month", pagamento_ora_salone))
        .order_by(extract("month", pagamento_ora_salone))
    )
    rev_rows = {int(r.month): float(r.revenue) for r in rev_result.all()}

    # Monthly expenses
    exp_result = await db.execute(
        select(
            extract("month", Expense.date).label("month"),
            func.sum(Expense.amount).label("expenses"),
        )
        .where(extract("year", Expense.date) == target_year, Expense.date <= oggi)
        .group_by(extract("month", Expense.date))
        .order_by(extract("month", Expense.date))
    )
    exp_rows = {int(r.month): float(r.expenses) for r in exp_result.all()}

    # Monthly appointments
    appt_result = await db.execute(
        select(
            extract("month", appuntamento_ora_salone).label("month"),
            func.count().label("count"),
        )
        .where(
            and_(
                extract("year", appuntamento_ora_salone) == target_year,
                Appointment.start_time < domani,
                Appointment.status.in_([AppointmentStatus.confirmed, AppointmentStatus.completed]),
            )
        )
        .group_by(extract("month", appuntamento_ora_salone))
        .order_by(extract("month", appuntamento_ora_salone))
    )
    appt_rows = {int(r.month): int(r.count) for r in appt_result.all()}

    MONTH_NAMES = ["Gen", "Feb", "Mar", "Apr", "Mag", "Giu",
                   "Lug", "Ago", "Set", "Ott", "Nov", "Dic"]

    return [
        {
            "month": MONTH_NAMES[m - 1],
            "month_num": m,
            "revenue": rev_rows.get(m, 0.0),
            "expenses": exp_rows.get(m, 0.0),
            "net_margin": rev_rows.get(m, 0.0) - exp_rows.get(m, 0.0),
            "appointments": appt_rows.get(m, 0),
        }
        for m in range(1, 13)
    ]
