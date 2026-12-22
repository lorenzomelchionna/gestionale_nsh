import enum
from datetime import datetime
from sqlalchemy import String, Enum, Boolean, DateTime, Integer, func
from sqlalchemy.orm import Mapped, mapped_column, validates
from app.database import Base
from app.utils.posta import normalizza_email


class UserRole(str, enum.Enum):
    admin = "admin"
    collaborator = "collaborator"


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[UserRole] = mapped_column(Enum(UserRole), default=UserRole.collaborator, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    # Entra nei token del sito: aumentarla li fa smettere di valere tutti.
    # Vedi `services/sessioni_sito.py`.
    versione_sessioni: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    @validates("email")
    def _email_minuscola(self, _campo, valore):
        return normalizza_email(valore)
