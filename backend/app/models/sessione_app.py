"""Le sessioni dell'app, una riga per telefono.

Il sito usa token firmati che nessuno può ritirare: scadono e basta. Per un
telefono non va bene, perché un telefono si perde. Qui ogni accesso dall'app
lascia una riga, e chiudere la riga chiude il telefono (subito: vedi
`services/sessioni_app.verifica`).

L'iscrizione alle notifiche sta nella stessa riga di proposito: un telefono
scollegato non deve più ricevere niente, e con due tabelle prima o poi
qualcuno chiude l'una e dimentica l'altra.
"""
from datetime import datetime
from typing import Optional

from sqlalchemy import (
    JSON, Boolean, CheckConstraint, DateTime, ForeignKey, Integer, String, Text, func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class SessioneApp(Base):
    __tablename__ = "sessioni_app"
    __table_args__ = (
        # Di una persona sola: staff o cliente, mai tutt'e due e mai nessuno.
        CheckConstraint(
            "(user_id IS NULL) <> (client_account_id IS NULL)",
            name="ck_sessioni_app_un_soggetto",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=True
    )
    client_account_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("client_accounts.id", ondelete="CASCADE"), index=True, nullable=True
    )

    # Impronte SHA-256, mai i token. Il precedente resta buono finché l'app
    # non dimostra di aver ricevuto quello nuovo: vedi `services/sessioni_app`.
    refresh_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    refresh_precedente_hash: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    precedente_valido: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    giro: Mapped[int] = mapped_column(Integer, default=1, nullable=False)

    piattaforma: Mapped[str] = mapped_column(String(10), nullable=False)  # android | ios | web
    dispositivo: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    versione_app: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)

    creata_il: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    ultimo_uso: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    scade_il: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    chiusa_il: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    motivo_chiusura: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)

    # Dove arrivano le notifiche. `expo`: l'indirizzo è il token di Expo.
    # `web`: è l'URL del servizio push del browser, con le sue due chiavi.
    push_canale: Mapped[Optional[str]] = mapped_column(String(10), nullable=True)
    push_indirizzo: Mapped[Optional[str]] = mapped_column(Text, unique=True, nullable=True)
    push_chiavi: Mapped[Optional[dict]] = mapped_column(JSON(none_as_null=True), nullable=True)
    push_iscritto_il: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
