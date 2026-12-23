from datetime import datetime, date
from typing import Optional, List  # List kept for relationships
from sqlalchemy import String, Boolean, DateTime, Date, Text, Integer, ForeignKey, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates
from app.database import Base
from app.utils.posta import normalizza_email
from app.utils.testo import senza_controlli


class ClientAccount(Base):
    """Login credentials for the online booking portal."""
    __tablename__ = "client_accounts"

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    # Entra nei token del sito: aumentarla li fa smettere di valere tutti.
    # Vedi `services/sessioni_sito.py`.
    versione_sessioni: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    # Non più usate dal 2026-12-23: il link è firmato (`services/reset_password.py`).
    # Restano perché al rilascio la versione vecchia le legge ancora.
    reset_token: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    reset_token_expires: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    # Email ownership. Until this is true the account holds no session: the
    # address was typed by someone, not yet shown to belong to them.
    email_verified: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # Hashed like a password — short-lived, but it is a credential while it lives.
    verification_code_hash: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    verification_expires: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    # Guessing budget for the current code; a 6-digit code is only safe with one.
    verification_attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    # Phone ownership — same shape as the four fields above, one channel later.
    # Lives here and not on `Client` (where the number itself is stored)
    # because it mirrors `email_verified` exactly: a login-time check on the
    # account row, no join needed, same table the address check already reads.
    phone_verified: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    phone_verification_code_hash: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    phone_verification_expires: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    phone_verification_attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    # Il numero corretto dalla schermata del codice («Numero sbagliato?»), in
    # attesa di prova. Sta qui e non sulla scheda finché il codice non torna:
    # la scheda può essere quella del salone, adottata per email, e
    # scriverci sopra un numero mai verificato vorrebbe dire mandare
    # conferme e promemoria a chiunque sia stato digitato per sbaglio.
    phone_pending: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    # One ClientAccount -> one Client
    client: Mapped[Optional["Client"]] = relationship("Client", back_populates="account", uselist=False)

    @validates("email")
    def _email_minuscola(self, _campo, valore):
        return normalizza_email(valore)


class Client(Base):
    """Salon client master record (used for both walk-in and online clients)."""
    __tablename__ = "clients"

    id: Mapped[int] = mapped_column(primary_key=True)
    first_name: Mapped[str] = mapped_column(String(100), nullable=False)
    last_name: Mapped[str] = mapped_column(String(100), nullable=False)
    phone: Mapped[Optional[str]] = mapped_column(String(30), index=True, nullable=True)
    email: Mapped[Optional[str]] = mapped_column(String(255), index=True, nullable=True)
    birth_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    # L'anno degli ultimi auguri di compleanno: il secondo giro della giornata
    # non deve ripeterli.
    auguri_anno: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)

    # Link to online account (optional – walk-in clients won't have one)
    account_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("client_accounts.id", ondelete="SET NULL"), nullable=True
    )
    account: Mapped[Optional["ClientAccount"]] = relationship(
        "ClientAccount", back_populates="client"
    )

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    # Relationships
    appointments: Mapped[List["Appointment"]] = relationship("Appointment", back_populates="client")
    messaggi: Mapped[List["RegistroMessaggio"]] = relationship("RegistroMessaggio", back_populates="client")
    payments: Mapped[List["Payment"]] = relationship("Payment", back_populates="client")
    waitlist_entries: Mapped[List["WaitlistEntry"]] = relationship("WaitlistEntry", back_populates="client", cascade="all, delete-orphan")

    @validates("first_name", "last_name", "notes")
    def _testo_pulito(self, _campo, valore):
        return senza_controlli(valore)

    @validates("email")
    def _email_minuscola(self, _campo, valore):
        return normalizza_email(valore)


def scheda_in_uso():
    """Le schede che il gestionale tratta come clienti (condizione SQL).

    Attive, e o senza account (le crea il salone, o chi prenota senza
    registrarsi) o con un account che ha finito la registrazione: email e
    telefono verificati, le stesse condizioni del login.

    Il perché (2026-10-22, «alcune clienti escono due volte» nella scelta
    della cliente di un appuntamento nuovo): `register` crea subito la scheda
    dell'account, e la riunisce a quella del salone solo quando il numero è
    dimostrato col codice WhatsApp. Chi si registra e non finisce lascia una
    seconda scheda col suo nome, attiva, mai unita — e compariva ovunque: nella
    scelta della cliente, nei messaggi, negli auguri (due volte alla stessa
    persona), e nella chat, che con due schede sullo stesso numero non ne
    collegava nessuna. Finché la registrazione non è completa quella scheda
    non è una cliente: non ha appuntamenti, perché senza verifica non si
    accede. Completata la verifica, si unisce o compare da sola.
    """
    from sqlalchemy import and_, or_
    return and_(
        Client.is_active == True,  # noqa: E712 — confronto SQL
        or_(
            Client.account_id.is_(None),
            Client.account.has(and_(
                ClientAccount.email_verified == True,  # noqa: E712
                ClientAccount.phone_verified == True,  # noqa: E712
            )),
        ),
    )


async def scheda_eliminata(db: AsyncSession, account: ClientAccount) -> bool:
    """Il salone ha eliminato la scheda di questo account.

    Si guarda la scheda invece di spegnere anche l'account: ripristinandola la
    cliente rientra da sola, e un account spento per un altro motivo resta
    spento.
    """
    return (await db.execute(
        select(Client.id)
        .where(Client.account_id == account.id, Client.is_active == False)  # noqa: E712
        .limit(1)
    )).first() is not None
