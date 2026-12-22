from typing import Annotated
from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from app.database import get_db
from app.models.booking_config import BookingConfig
from app.models.user import User
from app.schemas.booking_config import BookingConfigUpdate, BookingConfigOut, ChiusureOut
from app.dependencies import get_current_user, require_admin

router = APIRouter(prefix="/settings", tags=["Settings"])

MESSAGGI = ("whatsapp_booking_message", "whatsapp_reminder_message")


@router.get("/booking", response_model=BookingConfigOut)
async def get_booking_config(
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(require_admin)],
):
    result = await db.execute(select(BookingConfig).limit(1))
    cfg = result.scalar_one_or_none()
    if not cfg:
        cfg = BookingConfig()
        db.add(cfg)
        await db.flush()
        await db.refresh(cfg)
    return BookingConfigOut.model_validate(cfg)


@router.get("/chiusure", response_model=ChiusureOut)
async def get_chiusure(
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
):
    """Giorni di chiusura del salone, per il calendario di tutto lo staff.

    La configurazione intera resta da admin (ci sono i testi WhatsApp e le
    regole di prenotazione), ma i giorni di chiusura servono a chiunque
    prenda un appuntamento: fino al 2026-12-07 il calendario di un
    collaboratore non li riceveva e disegnava sempre domenica e lunedì chiusi,
    senza ferie né festivi — cioè lasciava prenotare a salone chiuso.

    Sola lettura e senza creare la riga se manca: in quel caso valgono i
    default, gli stessi del modello.
    """
    cfg = (await db.execute(select(BookingConfig).limit(1))).scalar_one_or_none()
    if cfg is None:
        return ChiusureOut()
    return ChiusureOut.model_validate(cfg)


@router.put("/booking", response_model=BookingConfigOut)
async def update_booking_config(
    payload: BookingConfigUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(require_admin)],
):
    result = await db.execute(select(BookingConfig).limit(1))
    cfg = result.scalar_one_or_none()
    if not cfg:
        cfg = BookingConfig()
        db.add(cfg)
        await db.flush()

    # `mode="json"`: le date delle chiusure finiscono in una colonna JSON, che
    # un `date` di Python non lo sa scrivere.
    #
    # Un null vale solo per i due messaggi, dove vuol dire «torna al testo
    # predefinito»; sugli altri campi lo si ignora, come sempre.
    for field, value in payload.model_dump(mode="json", exclude_unset=True).items():
        if value is not None or field in MESSAGGI:
            setattr(cfg, field, value)
    await db.flush()
    # Refresh so all attributes are loaded in this async context; otherwise
    # model_validate triggers a lazy load outside the greenlet (MissingGreenlet).
    await db.refresh(cfg)
    return BookingConfigOut.model_validate(cfg)
