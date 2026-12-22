import enum
from datetime import datetime
from typing import Iterable, Optional
from sqlalchemy import String, Enum, DateTime, Numeric, ForeignKey, func, Date
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.database import Base


class PaymentMethod(str, enum.Enum):
    cash = "contanti"
    card = "carta"
    mixed = "misto"


class PaymentType(str, enum.Enum):
    service = "servizio"
    product = "prodotto"
    # La vendita di un buono regalo. Un tipo suo e non `service`: non è un
    # servizio erogato, è credito venduto, e nei conti va potuto separare —
    # altrimenti il mese in cui si vendono dieci gift card sembra un mese di
    # lavoro record. Il riscatto invece non genera nessun pagamento: i soldi
    # erano già entrati qui.
    gift_card = "gift card"


class Payment(Base):
    __tablename__ = "payments"

    id: Mapped[int] = mapped_column(primary_key=True)
    client_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("clients.id", ondelete="SET NULL"), nullable=True
    )
    appointment_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("appointments.id", ondelete="SET NULL"), nullable=True
    )
    amount: Mapped[float] = mapped_column(Numeric(10, 2), nullable=False)
    method: Mapped[PaymentMethod] = mapped_column(Enum(PaymentMethod), nullable=False)
    type: Mapped[PaymentType] = mapped_column(Enum(PaymentType), default=PaymentType.service, nullable=False)
    date: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    notes: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)

    # Split payment: valorizzati solo quando method == "misto"
    cash_amount: Mapped[Optional[float]] = mapped_column(Numeric(10, 2), nullable=True)
    card_amount: Mapped[Optional[float]] = mapped_column(Numeric(10, 2), nullable=True)

    # Uno storno è una riga in più, con gli importi cambiati di segno, che
    # punta a quella che corregge: la cassa si raddrizza da sola in ogni somma
    # e resta scritto cosa era stato registrato. Unico: uno storno solo a testa.
    reverses_payment_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("payments.id", ondelete="SET NULL"), nullable=True, unique=True
    )
    # Chi l'ha registrato. Vuoto per gli incassi di prima del 2026-12-22.
    created_by_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    client: Mapped[Optional["Client"]] = relationship("Client", back_populates="payments")
    appointment: Mapped[Optional["Appointment"]] = relationship("Appointment", back_populates="payments")


def incassi_validi(payments: Iterable[Payment], tipo: PaymentType) -> list[Payment]:
    """Gli incassi di un tipo che contano ancora: né stornati né storni.

    Vuole tutti i pagamenti della visita: lo storno di un incasso ha lo stesso
    `appointment_id`, quindi arriva insieme a lui.
    """
    payments = list(payments)
    stornati = {p.reverses_payment_id for p in payments}
    return [
        p for p in payments
        if p.type == tipo and p.reverses_payment_id is None and p.id not in stornati
    ]
