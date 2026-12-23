from datetime import datetime, date
from typing import List, Optional
from pydantic import BaseModel, field_validator
from app.models.waitlist import WaitlistEntry, WaitlistStatus
from app.utils.testo import testo_entro


class WaitlistCreate(BaseModel):
    """Payload per creare un'iscrizione alla lista d'attesa."""
    service_id: int
    collaborator_id: Optional[int] = None   # None = qualsiasi collaboratore
    preferred_date: Optional[date] = None   # None = qualsiasi data
    notes: Optional[str] = None

    @field_validator("notes")
    @classmethod
    def _nota_corta(cls, v: Optional[str]) -> Optional[str]:
        return testo_entro(500, v, vuoto_ammesso=True)


class AvvisoPosto(BaseModel):
    """Corpo facoltativo di `POST /waitlist/{id}/notify`."""
    # Aggiunto al messaggio: «giovedì alle 15 con Marco».
    testo: Optional[str] = None
    # L'ha già sentita il salone, al telefono: si segna e basta.
    solo_segna: bool = False

    @field_validator("testo")
    @classmethod
    def _testo_corto(cls, v: Optional[str]) -> Optional[str]:
        return testo_entro(500, v, vuoto_ammesso=True)


class WaitlistOut(BaseModel):
    model_config = {"from_attributes": True}

    id: int
    client_id: int
    service_id: int
    collaborator_id: Optional[int]
    preferred_date: Optional[date]
    notes: Optional[str]
    status: WaitlistStatus
    notified_at: Optional[datetime]
    created_at: datetime


class WaitlistOutWithNames(WaitlistOut):
    client_name: str = ""
    service_name: str = ""
    collaborator_name: Optional[str] = None
    # Per il salone: come la si raggiunge. Alla cliente non servono.
    client_phone: Optional[str] = None
    client_has_email: bool = False

    @classmethod
    def da(cls, e: WaitlistEntry) -> "WaitlistOutWithNames":
        """Con `client`, `service` e `collaborator` già caricati."""
        out = cls.model_validate(e)
        out.client_name = f"{e.client.first_name} {e.client.last_name}" if e.client else ""
        out.client_phone = e.client.phone if e.client else None
        out.client_has_email = bool(e.client and e.client.email)
        out.service_name = e.service.name if e.service else ""
        if e.collaborator:
            out.collaborator_name = f"{e.collaborator.first_name} {e.collaborator.last_name}"
        return out


class WaitlistAvvisata(WaitlistOutWithNames):
    """La risposta di «Avvisa»: da dove l'avviso è partito."""
    via: List[str] = []
