"""Celery tasks for appointment reminders and booking notifications."""
import asyncio
import logging
from datetime import datetime, timedelta, timezone
from sqlalchemy import select, and_, or_, extract
from sqlalchemy.orm import selectinload
from app.tasks.celery_app import celery_app

DISTANZA_DALLA_CONFERMA = timedelta(hours=1)

log = logging.getLogger("nsh.attivita")


def _run_async(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


# ── Periodic: reminders (email + WA, single timing) ──────────────

@celery_app.task(name="app.tasks.reminders.send_appointment_reminders")
def send_appointment_reminders():
    """
    Send reminders (email + WhatsApp) for appointments starting in
    `whatsapp_reminder_hours` from now (default 24h). Runs every 15 min.

    Ogni giro batte anche il cuore del worker (`app/battito.py`): se beat o
    il worker si fermano, il silenzio diventa un allarme.
    """
    from app.battito import batti

    try:
        _run_async(_async_send_reminders())
    except Exception:
        batti(riuscito=False)
        raise
    batti()


async def _async_send_reminders():
    from app.database import create_task_session_factory
    from app.models.appointment import Appointment, AppointmentStatus
    from app.models.booking_config import BookingConfig
    from app.utils.notifications import notify_appointment_reminder

    now = datetime.now(timezone.utc)

    task_engine, session_factory = create_task_session_factory()
    try:
        async with session_factory() as db:
            cfg_result = await db.execute(select(BookingConfig).limit(1))
            cfg = cfg_result.scalar_one_or_none()

            # Everything confirmed that starts within the next `hours` and has
            # not had its reminder — not just the 15-minute slice `hours`
            # away. That slice missed every booking made less than `hours`
            # ahead (they are born inside it), and lost for good whatever
            # fell in a tick the worker skipped while restarting.
            # `reminder_sent` is what prevents repeats.
            hours = cfg.whatsapp_reminder_hours if cfg else 24
            window_end = now + timedelta(hours=hours)
            # A confirmation that just arrived is its own reminder for a
            # while; sending both within minutes is one paid message too many.
            quiet_since = now - DISTANZA_DALLA_CONFERMA

            result = await db.execute(
                select(Appointment)
                .options(
                    selectinload(Appointment.client),
                    selectinload(Appointment.collaborator),
                    selectinload(Appointment.appointment_services),
                )
                .where(
                    and_(
                        Appointment.start_time > now,
                        Appointment.start_time <= window_end,
                        Appointment.status == AppointmentStatus.confirmed,
                        Appointment.reminder_sent == False,
                        or_(
                            Appointment.confirmation_sent_at.is_(None),
                            Appointment.confirmation_sent_at <= quiet_since,
                        ),
                    )
                )
            )
            for appt in result.scalars().all():
                try:
                    # Il flag va acceso solo se `notify_appointment_reminder`
                    # dice che qualcosa è davvero arrivato (o che non c'era
                    # niente da tentare). `False` vuol dire che almeno un
                    # canale è stato tentato ed è fallito: lasciarlo `False`
                    # fa sì che questo appuntamento ricompaia nella finestra
                    # al prossimo giro, invece di perdere il promemoria per
                    # sempre con solo una riga di log a saperlo.
                    gestito = await notify_appointment_reminder(db, appt)
                    if gestito:
                        appt.reminder_sent = True
                        appt.whatsapp_reminder_sent = True
                except Exception:
                    log.exception(
                        "promemoria non inviato",
                        extra={"id_appuntamento": appt.id},
                    )

            await db.commit()
    finally:
        await task_engine.dispose()


# ── Periodic: birthday greetings ─────────────────────────────────

@celery_app.task(name="app.tasks.reminders.send_birthday_greetings")
def send_birthday_greetings():
    """Send birthday greetings (email + WA) every day."""
    _run_async(_async_send_birthday_greetings())


async def _async_send_birthday_greetings():
    from app.database import create_task_session_factory
    from app.models.client import Client, scheda_in_uso
    from app.utils.notifications import notify_birthday

    today = datetime.now(timezone.utc).date()

    task_engine, session_factory = create_task_session_factory()
    try:
        async with session_factory() as db:
            result = await db.execute(
                select(Client).where(
                    and_(
                        # Solo schede in uso: prima anche quelle disattivate e
                        # quelle di registrazioni mai finite, cioè due auguri
                        # alla stessa persona.
                        scheda_in_uso(),
                        Client.birth_date.isnot(None),
                        extract("month", Client.birth_date) == today.month,
                        extract("day", Client.birth_date) == today.day,
                    )
                )
            )
            for client in result.scalars().all():
                try:
                    await notify_birthday(db, client)
                except Exception:
                    log.exception(
                        "auguri non inviati", extra={"id_cliente": client.id}
                    )
    finally:
        await task_engine.dispose()


# ── One-shot: booking confirmation (email + WA) ──────────────────

@celery_app.task(name="app.tasks.reminders.send_booking_confirmation")
def send_booking_confirmation_task(appointment_id: int):
    """Sent immediately when an appointment is confirmed (email + WA)."""
    _run_async(_async_send_booking_confirmation(appointment_id))


async def _async_send_booking_confirmation(appointment_id: int):
    from app.database import create_task_session_factory
    from app.models.appointment import Appointment, AppointmentService
    from app.utils.notifications import notify_booking_confirmation

    task_engine, session_factory = create_task_session_factory()
    try:
        async with session_factory() as db:
            result = await db.execute(
                select(Appointment)
                .options(
                    selectinload(Appointment.client),
                    selectinload(Appointment.collaborator),
                    # I servizi danno il titolo all'evento del calendario
                    # allegato alla conferma (`utils/calendario.py`).
                    selectinload(Appointment.appointment_services)
                    .selectinload(AppointmentService.service),
                )
                .where(Appointment.id == appointment_id)
            )
            appt = result.scalar_one_or_none()
            if not appt:
                return
            if await notify_booking_confirmation(db, appt):
                appt.confirmation_sent_at = datetime.now(timezone.utc)
                await db.commit()
    finally:
        await task_engine.dispose()


# ── Il salone rifiuta, annulla o sposta: avviso alla cliente ──────

# Chi trascina un appuntamento spesso lo corregge subito dopo: si aspetta che
# abbia finito, e parte un avviso solo.
ATTESA_SPOSTAMENTO = 3 * 60


@celery_app.task(name="app.tasks.reminders.avvisa_cliente")
def avvisa_cliente(appointment_id: int, tipo: str):
    """`tipo`: «rifiuto», «annullamento» o «spostamento»."""
    _run_async(_async_avvisa_cliente(appointment_id, tipo))


async def _async_avvisa_cliente(appointment_id: int, tipo: str) -> bool:
    from app.database import create_task_session_factory
    from app.models.appointment import Appointment, AppointmentStatus, appointment_detail_loads
    from app.utils.notifications import notify_client_change

    task_engine, session_factory = create_task_session_factory()
    try:
        async with session_factory() as db:
            # Bloccata e svuotata prima di spedire: due compiti insieme non
            # devono trovare entrambi uno spostamento da annunciare.
            await db.execute(
                select(Appointment.id).where(Appointment.id == appointment_id).with_for_update()
            )
            appt = (await db.execute(
                select(Appointment).options(*appointment_detail_loads()).where(Appointment.id == appointment_id)
            )).scalar_one_or_none()
            if not appt:
                return False
            prima = appt.spostato_da
            if tipo == "spostamento":
                if prima is None:
                    return False  # già detto, da uno spostamento successivo
                if appt.status != AppointmentStatus.confirmed:
                    return False  # annullato nel frattempo: lo dice l'altro avviso
            resta = None
            if tipo == "rifiuto" and appt.sostituisce is not None:
                # Solo se vale ancora davvero, altrimenti è un rifiuto e basta.
                if appt.sostituisce.status == AppointmentStatus.confirmed:
                    resta = appt.sostituisce
            appt.spostato_da = None
            await db.commit()
            appt = (await db.execute(
                select(Appointment).options(*appointment_detail_loads()).where(Appointment.id == appointment_id)
                .execution_options(populate_existing=True)
            )).scalar_one()
            if tipo == "spostamento" and appt.start_time == prima:
                return False  # rimesso dov'era: per lei non è cambiato niente
            return await notify_client_change(db, appt, tipo, prima=prima, resta=resta)
    finally:
        await task_engine.dispose()


# ── Notifiche ai telefoni dello staff (app) ──────────────────────

# Expo consiglia di guardare le ricevute un quarto d'ora dopo l'invio.
ATTESA_RICEVUTE = 15 * 60


@celery_app.task(name="app.tasks.reminders.push_staff")
def push_staff(tipo: str, id_oggetto: int):
    """Un avviso a tutti i telefoni dello staff (vedi `services/push.py`)."""
    ricevute = _run_async(_async_push_staff(tipo, id_oggetto))
    if ricevute:
        controlla_ricevute_push.apply_async(
            args=[ricevute, datetime.now(timezone.utc).isoformat()],
            countdown=ATTESA_RICEVUTE,
        )


def _accoda_avviso(tipo: str, id_oggetto: int) -> None:
    """L'avviso ai telefoni, in un compito a parte.

    Non solleva mai e non aspetta nessuno: chi lo chiama deve ancora mandare
    l'email, e un Expo lento non la deve ritardare.
    """
    from app.services import push

    try:
        if push.expo_acceso() or push.web_acceso():
            push_staff.delay(tipo, id_oggetto)
    except Exception:
        log.exception("notifica ai telefoni non accodata", extra={"tipo": tipo})


async def _async_push_staff(tipo: str, id_oggetto: int) -> dict[str, int]:
    from app.database import create_task_session_factory
    from app.services import push

    if not (push.expo_acceso() or push.web_acceso()):
        return {}
    task_engine, session_factory = create_task_session_factory()
    try:
        async with session_factory() as db:
            return await push.avvisa_staff(db, tipo, id_oggetto)
    finally:
        await task_engine.dispose()


@celery_app.task(name="app.tasks.reminders.controlla_ricevute_push")
def controlla_ricevute_push(ricevute: dict[str, int], inviate_il: str):
    """Toglie le notifiche ai telefoni che non hanno più l'app."""
    _run_async(_async_controlla_ricevute(ricevute, datetime.fromisoformat(inviate_il)))


async def _async_controlla_ricevute(ricevute: dict[str, int], inviate_il: datetime):
    from app.database import create_task_session_factory
    from app.services import push

    task_engine, session_factory = create_task_session_factory()
    try:
        async with session_factory() as db:
            await push.controlla_ricevute(db, ricevute, inviate_il)
    finally:
        await task_engine.dispose()


@celery_app.task(name="app.tasks.reminders.notify_new_booking")
def notify_new_booking(appointment_id: int):
    """Notify salon staff of a new online booking."""
    _accoda_avviso("prenotazione", appointment_id)
    _run_async(_async_notify_new_booking(appointment_id))


async def _async_notify_new_booking(appointment_id: int):
    from app.database import create_task_session_factory
    from app.models.appointment import Appointment, appointment_detail_loads
    from app.utils.notifications import notify_staff_new_booking

    task_engine, session_factory = create_task_session_factory()
    try:
        async with session_factory() as db:
            result = await db.execute(
                select(Appointment)
                .options(*appointment_detail_loads())
                .where(Appointment.id == appointment_id)
            )
            appt = result.scalar_one_or_none()
            if not appt:
                log.warning(
                    "prenotazione sparita prima di poterla annunciare",
                    extra={"id_appuntamento": appointment_id},
                )
                return
            sent = await notify_staff_new_booking(db, appt)
            # An online booking nobody hears about is the failure this task
            # exists to prevent, so a silent salon is logged as a problem
            # rather than as a successful run.
            if not sent:
                log.error(
                    "nessun indirizzo dello staff a cui annunciare la prenotazione",
                    extra={"id_appuntamento": appointment_id},
                )
    finally:
        await task_engine.dispose()


@celery_app.task(name="app.tasks.reminders.notify_change_request")
def notify_change_request(appointment_id: int):
    """Avvisa lo staff di una richiesta di modifica dal portale."""
    _accoda_avviso("modifica", appointment_id)
    _run_async(_async_notify_change_request(appointment_id))


async def _async_notify_change_request(appointment_id: int):
    from app.database import create_task_session_factory
    from app.models.appointment import Appointment, appointment_detail_loads
    from app.utils.notifications import notify_staff_change_request

    task_engine, session_factory = create_task_session_factory()
    try:
        async with session_factory() as db:
            async def carica(i):
                return (await db.execute(
                    select(Appointment).options(*appointment_detail_loads()).where(Appointment.id == i)
                )).scalar_one_or_none()

            nuovo = await carica(appointment_id)
            vecchio = await carica(nuovo.replaces_appointment_id) if nuovo and nuovo.replaces_appointment_id else None
            if not nuovo or not vecchio:
                log.warning(
                    "richiesta di modifica sparita prima di poterla annunciare",
                    extra={"id_appuntamento": appointment_id},
                )
                return
            if not await notify_staff_change_request(db, nuovo, vecchio):
                log.error(
                    "nessun indirizzo dello staff a cui annunciare la richiesta di modifica",
                    extra={"id_appuntamento": appointment_id},
                )
    finally:
        await task_engine.dispose()


@celery_app.task(name="app.tasks.reminders.notify_client_cancellation")
def notify_client_cancellation(appointment_id: int, tipo: str = "confermato"):
    """Avvisa lo staff che la cliente ha annullato o ritirato dal portale."""
    _accoda_avviso("annullamento", appointment_id)
    _run_async(_async_notify_client_cancellation(appointment_id, tipo))


async def _async_notify_client_cancellation(appointment_id: int, tipo: str):
    from app.database import create_task_session_factory
    from app.models.appointment import Appointment, appointment_detail_loads
    from app.utils.notifications import notify_staff_client_cancellation

    task_engine, session_factory = create_task_session_factory()
    try:
        async with session_factory() as db:
            appt = (await db.execute(
                select(Appointment).options(*appointment_detail_loads()).where(Appointment.id == appointment_id)
            )).scalar_one_or_none()
            if not appt:
                log.warning(
                    "appuntamento annullato sparito prima di poterlo annunciare",
                    extra={"id_appuntamento": appointment_id},
                )
                return
            if not await notify_staff_client_cancellation(db, appt, tipo):
                log.error(
                    "nessun indirizzo dello staff a cui annunciare l'annullamento",
                    extra={"id_appuntamento": appointment_id},
                )
    finally:
        await task_engine.dispose()


# Backwards compat alias (old call site used send_whatsapp_confirmation)
@celery_app.task(name="app.tasks.reminders.send_whatsapp_confirmation")
def send_whatsapp_confirmation(appointment_id: int):
    """Deprecated alias — routes to the dual-channel confirmation task."""
    _run_async(_async_send_booking_confirmation(appointment_id))


@celery_app.task(name="app.tasks.reminders.send_gift_card")
def send_gift_card_task(gift_card_id: int):
    """Manda il buono al destinatario, appena la vendita è registrata."""
    _run_async(_async_send_gift_card(gift_card_id))


async def _async_send_gift_card(gift_card_id: int):
    from datetime import datetime, timezone

    from app.database import create_task_session_factory
    from app.models.gift_card import GiftCard
    from app.utils.email import send_gift_card_email

    task_engine, session_factory = create_task_session_factory()
    try:
        async with session_factory() as db:
            result = await db.execute(
                select(GiftCard).where(GiftCard.id == gift_card_id)
            )
            card = result.scalar_one_or_none()
            if not card:
                return
            from app.services.registro import invio
            with invio("buono_regalo"):
                await send_gift_card_email(card)
            # Segnato solo dopo l'invio riuscito: se `send_gift_card_email`
            # solleva, il campo resta vuoto e la scheda continua a dire che
            # l'email non è mai partita — che è la verità.
            card.email_sent_at = datetime.now(timezone.utc)
            await db.commit()
    finally:
        await task_engine.dispose()


# ── Messaggi a molte clienti (pagina Messaggi) ────────────────────

@celery_app.task(name="app.tasks.reminders.lavora_invio")
def lavora_invio(invio_id: int):
    """Un gruppo di destinatarie, poi si rimette in coda dietro agli altri compiti."""
    if _run_async(_async_lavora_invio(invio_id)):
        lavora_invio.delay(invio_id)


async def _async_lavora_invio(invio_id: int) -> bool:
    from app.database import create_task_session_factory
    from app.services import invii

    task_engine, session_factory = create_task_session_factory()
    try:
        async with session_factory() as db:
            return await invii.lavora(db, invio_id)
    finally:
        await task_engine.dispose()


@celery_app.task(name="app.tasks.reminders.riprendi_invii")
def riprendi_invii():
    """Rimette in coda gli invii fermi. Chi l'ha già ricevuto non lo riceve di nuovo."""
    for invio_id in _run_async(_async_invii_fermi()):
        log.warning("invio di massa ripreso", extra={"id_invio": invio_id})
        lavora_invio.delay(invio_id)


async def _async_invii_fermi() -> list[int]:
    from app.database import create_task_session_factory
    from app.services import invii

    task_engine, session_factory = create_task_session_factory()
    try:
        async with session_factory() as db:
            return await invii.fermi(db)
    finally:
        await task_engine.dispose()


# ── Ogni notte: registro dei messaggi oltre i sei mesi ─────────────

@celery_app.task(name="app.tasks.reminders.pulisci_registro_messaggi")
def pulisci_registro_messaggi():
    """Cancella le righe del registro più vecchie di sei mesi."""
    _run_async(_async_pulisci_registro())


async def _async_pulisci_registro():
    from app.database import create_task_session_factory
    from app.services import invii
    from app.services.registro import pulisci

    task_engine, session_factory = create_task_session_factory()
    try:
        async with session_factory() as db:
            cancellate = await pulisci(db)
            await invii.pulisci(db)
            await db.commit()
            log.info("registro messaggi pulito", extra={"righe_cancellate": cancellate})
    finally:
        await task_engine.dispose()


# ── Ogni notte: sessioni dell'app finite da un mese ────────────────

@celery_app.task(name="app.tasks.reminders.pulisci_sessioni_app")
def pulisci_sessioni_app():
    """Cancella le sessioni dell'app chiuse o scadute da più di un mese."""
    _run_async(_async_pulisci_sessioni())


async def _async_pulisci_sessioni():
    from app.database import create_task_session_factory
    from app.services.sessioni_app import pulisci

    task_engine, session_factory = create_task_session_factory()
    try:
        async with session_factory() as db:
            cancellate = await pulisci(db)
            await db.commit()
            log.info("sessioni dell'app pulite", extra={"righe_cancellate": cancellate})
    finally:
        await task_engine.dispose()


# ── Ogni notte: richieste online mai confermate, passate da una settimana ──

@celery_app.task(name="app.tasks.reminders.chiudi_richieste_scadute")
def chiudi_richieste_scadute():
    """Annulla le richieste rimaste «in attesa» oltre il loro giorno."""
    _run_async(_async_chiudi_richieste())


async def _async_chiudi_richieste():
    from app.database import create_task_session_factory
    from app.services.modifiche import chiudi_scadute

    task_engine, session_factory = create_task_session_factory()
    try:
        async with session_factory() as db:
            chiuse = await chiudi_scadute(db)
            await db.commit()
            log.info("richieste scadute chiuse", extra={"righe_chiuse": chiuse})
    finally:
        await task_engine.dispose()
