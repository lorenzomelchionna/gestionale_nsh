"""Un messaggio scritto a mano per molte clienti, e a chi è arrivato.

Fino al 2026-12-22 l'invio girava dentro la richiesta web: con qualche
centinaio di clienti sono minuti, e se la connessione cadeva la pagina non
diceva niente. Si ripremeva, e chi l'aveva già ricevuto lo riceveva di nuovo.
Ora ogni destinataria è una riga col suo stato: lavora il worker, un invio
interrotto riparte da chi manca, e lo stesso messaggio non parte due volte per
sbaglio (`services/invii.py`).

Si cancella dopo sei mesi, come il registro dei messaggi.
"""
import enum
from datetime import datetime
from typing import Optional

from sqlalchemy import (
    JSON, Boolean, DateTime, ForeignKey, Index, String, Text, UniqueConstraint, func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class StatoInvio(str, enum.Enum):
    in_corso = "in_corso"
    finito = "finito"


class StatoDestinatario(str, enum.Enum):
    da_inviare = "da_inviare"
    # Scritto **prima** di spedire. Se il worker muore proprio qui non si sa se
    # il messaggio è partito, e non si riprova: meglio una cliente senza che
    # una cliente con due.
    in_invio = "in_invio"
    inviato = "inviato"
    saltato = "saltato"
    errore = "errore"


class InvioMassa(Base):
    __tablename__ = "invii_massa"

    id: Mapped[int] = mapped_column(primary_key=True)
    creato_il: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    # Quando si è mosso per l'ultima volta: è così che si riconosce uno fermo.
    aggiornato_il: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    user_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    canale: Mapped[str] = mapped_column(String(16), nullable=False)
    oggetto: Mapped[str] = mapped_column(Text, nullable=False)
    testo: Mapped[str] = mapped_column(Text, nullable=False)
    filtro: Mapped[dict] = mapped_column(JSON, nullable=False)
    stato: Mapped[str] = mapped_column(String(20), nullable=False, default=StatoInvio.in_corso.value)

    __table_args__ = (Index("ix_invii_massa_creato_il", "creato_il"),)


class InvioDestinatario(Base):
    __tablename__ = "invii_destinatari"

    id: Mapped[int] = mapped_column(primary_key=True)
    invio_id: Mapped[int] = mapped_column(
        ForeignKey("invii_massa.id", ondelete="CASCADE"), nullable=False
    )
    client_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("clients.id", ondelete="SET NULL"), nullable=True
    )
    stato: Mapped[str] = mapped_column(
        String(20), nullable=False, default=StatoDestinatario.da_inviare.value
    )
    # Vuoto: su quel canale non si è provato (niente recapito, o canale non scelto).
    email_ok: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    whatsapp_ok: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)

    __table_args__ = (
        UniqueConstraint("invio_id", "client_id", name="uq_invii_destinatari_invio_cliente"),
        Index("ix_invii_destinatari_invio_stato", "invio_id", "stato"),
    )
