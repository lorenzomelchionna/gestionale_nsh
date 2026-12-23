from datetime import date, datetime
from typing import Annotated, Optional
from pydantic import BaseModel, Field, field_validator, model_validator

from app.services.availability import MINUTI_SLOT
from app.utils.whatsapp import VARIABILI, graffe_sbagliate


class ChiusuraSalone(BaseModel):
    """Un periodo in cui il salone è chiuso, estremi compresi.

    Un giorno solo è `dal == al`.
    """
    dal: date
    al: date
    nota: str = Field("", max_length=80)

    @model_validator(mode="after")
    def _in_ordine(self):
        if self.al < self.dal:
            raise ValueError("La fine della chiusura viene prima dell'inizio")
        return self


class BookingConfigUpdate(BaseModel):
    is_enabled: bool | None = None
    # Gli stessi limiti dei campi nella pagina Impostazioni.
    min_advance_hours: int | None = Field(None, ge=0, le=72)
    max_advance_days: int | None = Field(None, ge=1, le=365)
    min_cancel_hours: int | None = Field(None, ge=0, le=168)
    slot_duration_minutes: int | None = None
    closed_weekdays: list[Annotated[int, Field(ge=0, le=6)]] | None = None
    # Il tetto evita che un errore nella pagina — o una richiesta scritta a
    # mano — riempia la configurazione che ogni calcolo di disponibilità legge.
    closed_dates: list[ChiusuraSalone] | None = Field(None, max_length=200)
    whatsapp_enabled: bool | None = None
    whatsapp_reminder_hours: int | None = Field(None, ge=1, le=168)
    whatsapp_booking_message: Optional[str] = None
    whatsapp_reminder_message: Optional[str] = None

    @field_validator("whatsapp_booking_message", "whatsapp_reminder_message")
    @classmethod
    def _graffe(cls, v: str | None) -> str | None:
        if v is not None and graffe_sbagliate(v):
            ammesse = ", ".join("{%s}" % nome for nome in VARIABILI)
            raise ValueError(f"Fra parentesi graffe si possono scrivere solo {ammesse}")
        return v

    # Il campo resta per le pagine aperte prima dell'aggiornamento, che lo
    # mandano ancora. La durata è una sola: vedi `MINUTI_SLOT`.
    @field_validator("slot_duration_minutes")
    @classmethod
    def _mezz_ora(cls, v: int | None) -> int | None:
        if v not in (None, MINUTI_SLOT):
            raise ValueError(f"Gli slot durano {MINUTI_SLOT} minuti")
        return v


class BookingConfigOut(BaseModel):
    model_config = {"from_attributes": True}

    id: int
    is_enabled: bool
    min_advance_hours: int
    max_advance_days: int
    min_cancel_hours: int
    slot_duration_minutes: int
    closed_weekdays: list[int] = [0, 1]
    closed_dates: list[ChiusuraSalone] = []
    whatsapp_enabled: bool
    whatsapp_reminder_hours: int
    whatsapp_booking_message: Optional[str] = None
    whatsapp_reminder_message: Optional[str] = None
    updated_at: datetime


class ChiusureOut(BaseModel):
    """Solo i giorni di chiusura: la parte della configurazione che serve a
    tutto lo staff (`GET /api/admin/settings/chiusure`)."""
    model_config = {"from_attributes": True}

    closed_weekdays: list[int] = [0, 1]
    closed_dates: list[ChiusuraSalone] = []
