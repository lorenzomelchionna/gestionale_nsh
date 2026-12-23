"""Celery tasks for appointment reminders and booking notifications."""
import asyncio
import logging
from calendar import isleap
from datetime import datetime, timedelta, timezone
from sqlalchemy import select, and_, func, or_, extract
from sqlalchemy.orm import selectinload
from app.tasks.celery_app import celery_app

DISTANZA_DALLA_CONFERMA = timedelta(hours=1)

log = logging.getLogger("nsh.attivita")


# Dopo uno spostamento il promemoria aspetta un po' più dell'avviso
# (`ATTESA_SPOSTAMENTO`). Non per sempre: se l'avviso non arriva mai, il
# promemoria con l'orario nuovo serve ancora di più.
PAUSA_DOPO_SPOSTAMENTO = timedelta(minutes=5)

# Quando riprovare un avviso che non è arrivato da nessuna parte, in secondi:
# coprono un'ora di Brevo o Twilio giù. Ognuna sotto l'ora, che è quando Redis
# considera perso un compito in attesa e lo consegna una seconda volta.
ATTESE = (60, 5 * 60, 15 * 60, 40 * 60)

# Con `acks_late` un compito interrotto da un riavvio torna in coda. Può
# arrivare un doppione, ma solo se il worker muore fra l'invio e la fine.
RITENTATO = {"bind": True, "acks_late": True, "max_retries": len(ATTESE)}

# Lo spazio dei blocchi degli avvisi: `blocca_agenda` usa l'id del
# collaboratore al primo posto, qui serve un numero che non sia mai un id.
BLOCCO_AVVISI = -1


def _ritenta(compito, errore: Exception, **argomenti):
    """Rimette in coda `compito`. Finiti i tentativi solleva `errore`, che
    arriva nei log e su Sentry."""
    volta = compito.request.retries
    if volta < len(ATTESE):
        log.warning("avviso da ritentare", extra={"compito": compito.name, "tentativo": volta + 1})
    raise compito.retry(
        exc=errore, countdown=ATTESE[min(volta, len(ATTESE) - 1)],
        kwargs={**(compito.request.kwargs or {}), **argomenti},
    )


async def _prenota(db, appointment_id: int, *, aspetta: bool = True) -> bool:
    """Un avviso alla volta per appuntamento, fino al commit.

    Non blocca la riga: l'invio dura anche dieci secondi, e in quel tempo dal
    calendario si deve poter lavorare.
    """
    if aspetta:
        await db.execute(select(func.pg_advisory_xact_lock(BLOCCO_AVVISI, appointment_id)))
        return True
    return bool((await db.execute(
        select(func.pg_try_advisory_xact_lock(BLOCCO_AVVISI, appointment_id))
    )).scalar())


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
                select(Appointment.id)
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
                        # Spostato da pochi minuti: chi l'ha trascinato può
                        # ancora rimetterlo a posto, e lei non sa niente.
                        or_(
                            Appointment.spostato_da.is_(None),
                            Appointment.updated_at <= now - PAUSA_DOPO_SPOSTAMENTO,
                        ),
                    )
                )
            )
            for appointment_id in result.scalars().all():
                try:
                    await _un_promemoria(db, appointment_id, notify_appointment_reminder)
                except Exception:
                    await db.rollback()
                    log.exception(
                        "promemoria non inviato",
                        extra={"id_appuntamento": appointment_id},
                    )
    finally:
        await task_engine.dispose()


# Un numero sbagliato o un WhatsApp bloccato non si aggiustano ritentando ogni
# quarto d'ora per un giorno intero: ogni volta si aspetta il doppio, e dopo
# sei ci si arrende. Coprono otto ore di Brevo o Twilio fermi.
TENTATIVI_PROMEMORIA = 6
ATTESA_PROMEMORIA = timedelta(minutes=14)


async def _da_riprovare(db, appt) -> bool:
    """Se è ora di (ri)mandare il promemoria, contando i fallimenti nel registro.

    Arrendersi è segnarlo come mandato: in agenda resta l'avviso «il promemoria
    non le è arrivato», e il salone la chiama. Contano solo i fallimenti dopo
    l'ultimo spostamento: per il nuovo orario si ricomincia.
    """
    from app.models.registro_messaggi import RegistroMessaggio as R

    spostato = select(func.max(R.creato_il)).where(
        R.appointment_id == appt.id, R.tipo == "spostamento",
    ).scalar_subquery()
    righe = (await db.execute(
        select(func.count(), func.max(R.creato_il))
        .where(
            R.appointment_id == appt.id, R.tipo == "promemoria", R.stato == "errore",
            or_(spostato.is_(None), R.creato_il > spostato),
        )
        .group_by(R.canale)
    )).all()
    if not righe:
        return True
    falliti, ultimo = max(r[0] for r in righe), max(r[1] for r in righe)
    if falliti >= TENTATIVI_PROMEMORIA:
        appt.reminder_sent = True
        appt.whatsapp_reminder_sent = True
        log.error("promemoria abbandonato", extra={"id_appuntamento": appt.id, "tentativi": falliti})
        return False
    return datetime.now(timezone.utc) - ultimo >= ATTESA_PROMEMORIA * 2 ** (falliti - 1)


async def _un_promemoria(db, appointment_id: int, invia) -> None:
    """Uno alla volta, salvato subito: se il worker si ferma a metà giro, chi
    l'ha già ricevuto non lo riceve di nuovo."""
    from app.models.appointment import Appointment, AppointmentStatus

    if not await _prenota(db, appointment_id, aspetta=False):
        await db.rollback()
        return  # ci sta pensando un altro worker
    appt = (await db.execute(
        select(Appointment)
        .options(
            selectinload(Appointment.client),
            selectinload(Appointment.collaborator),
            selectinload(Appointment.appointment_services),
        )
        .where(
            Appointment.id == appointment_id,
            Appointment.reminder_sent == False,  # noqa: E712
            Appointment.status == AppointmentStatus.confirmed,
        )
        .execution_options(populate_existing=True)
    )).scalar_one_or_none()
    if appt is None:
        await db.rollback()
        return
    if not await _da_riprovare(db, appt):
        await db.commit()
        return
    detto = appt.start_time
    # `False`: un canale è stato provato ed è fallito. Il segno resta spento e
    # l'appuntamento ricompare al prossimo giro.
    if await invia(db, appt):
        await db.refresh(appt, ["start_time", "reminder_sent"], with_for_update=True)
        # Spostato mentre partiva: per il nuovo orario ne serve un altro.
        if appt.start_time == detto:
            appt.reminder_sent = True
            appt.whatsapp_reminder_sent = True
    await db.commit()


# ── Periodic: birthday greetings ─────────────────────────────────

@celery_app.task(name="app.tasks.reminders.send_birthday_greetings")
def send_birthday_greetings():
    """Auguri di compleanno, per email. Due giri al giorno: il secondo recupera
    quelli saltati perché il worker si stava riavviando, senza ripeterli."""
    _run_async(_async_send_birthday_greetings())


async def _async_send_birthday_greetings():
    from app.database import create_task_session_factory
    from app.models.client import Client, scheda_in_uso
    from app.utils.notifications import notify_birthday
    from app.utils.tempo import oggi_salone

    today = oggi_salone()
    giorni = [(today.month, today.day)]
    # Chi è nata il 29 febbraio, negli anni che non ce l'hanno.
    if giorni == [(2, 28)] and not isleap(today.year):
        giorni.append((2, 29))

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
                        or_(*(
                            and_(
                                extract("month", Client.birth_date) == mese,
                                extract("day", Client.birth_date) == giorno,
                            ) for mese, giorno in giorni
                        )),
                        Client.auguri_anno.is_distinct_from(today.year),
                    )
                )
            )
            for client in result.scalars().all():
                try:
                    if await notify_birthday(db, client):
                        client.auguri_anno = today.year
                        await db.commit()
                except Exception:
                    log.exception(
                        "auguri non inviati", extra={"id_cliente": client.id}
                    )
    finally:
        await task_engine.dispose()


# ── One-shot: booking confirmation (email + WA) ──────────────────

@celery_app.task(name="app.tasks.reminders.send_booking_confirmation", **RITENTATO)
def send_booking_confirmation_task(self, appointment_id: int):
    """Sent immediately when an appointment is confirmed (email + WA)."""
    try:
        _run_async(_async_send_booking_confirmation(appointment_id))
    except Exception as e:
        _ritenta(self, e)


async def _async_send_booking_confirmation(appointment_id: int):
    from app.database import create_task_session_factory
    from app.models.appointment import Appointment, AppointmentService, AppointmentStatus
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
            # Annullato mentre la conferma era in coda: gliel'ha già detto
            # l'altro avviso.
            if not appt or appt.status != AppointmentStatus.confirmed:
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


@celery_app.task(name="app.tasks.reminders.avvisa_cliente", **RITENTATO)
def avvisa_cliente(self, appointment_id: int, tipo: str):
    """`tipo`: «rifiuto», «annullamento», «spostamento» o «proposta»."""
    try:
        _run_async(_async_avvisa_cliente(appointment_id, tipo))
    except Exception as e:
        _ritenta(self, e)


async def _async_avvisa_cliente(appointment_id: int, tipo: str) -> bool:
    from app.database import create_task_session_factory
    from app.models.appointment import Appointment, AppointmentStatus, appointment_detail_loads
    from app.utils.notifications import notify_client_change

    task_engine, session_factory = create_task_session_factory()
    try:
        async with session_factory() as db:
            # Due compiti insieme non devono trovare entrambi uno
            # spostamento da annunciare.
            await _prenota(db, appointment_id)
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
            elif tipo == "proposta":
                if appt.status != AppointmentStatus.rescheduled or appt.alternative_time is None:
                    return False  # le ha già risposto, o il salone ci ha ripensato
            elif appt.status not in (AppointmentStatus.cancelled, AppointmentStatus.rejected):
                return False  # rimesso in agenda prima che l'avviso partisse
            resta = None
            if tipo == "rifiuto" and appt.sostituisce is not None:
                # Solo se vale ancora davvero, altrimenti è un rifiuto e basta.
                if appt.sostituisce.status == AppointmentStatus.confirmed:
                    resta = appt.sostituisce
            detto = appt.start_time
            # Rimesso dov'era: per lei non è cambiato niente.
            uguale = tipo == "spostamento" and detto == prima
            # Se non arriva solleva, e `spostato_da` resta: è ancora l'orario
            # che lei conosce, per il prossimo tentativo.
            arrivato = not uguale and await notify_client_change(db, appt, tipo, prima=prima, resta=resta)
            await db.refresh(appt, ["start_time", "spostato_da"], with_for_update=True)
            # Spostato di nuovo durante l'invio: lei ora conosce `detto`, e il
            # resto lo dice l'avviso già in coda.
            appt.spostato_da = None if appt.start_time == detto else detto
            await db.commit()
            return arrivato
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


def _avviso_staff(compito, tipo: str | None, invia, *argomenti, solo_a) -> None:
    """Notifica ai telefoni (una volta) ed email, ritentata a chi manca."""
    if tipo and not compito.request.retries:
        _accoda_avviso(tipo, argomenti[0])
    try:
        _run_async(invia(*argomenti, solo_a))
    except Exception as e:
        _ritenta(compito, e, solo_a=getattr(e, "mancanti", None) or solo_a)


@celery_app.task(name="app.tasks.reminders.notify_new_booking", **RITENTATO)
def notify_new_booking(self, appointment_id: int, solo_a: list[str] | None = None):
    """Notify salon staff of a new online booking."""
    _avviso_staff(self, "prenotazione", _async_notify_new_booking, appointment_id, solo_a=solo_a)


async def _async_notify_new_booking(appointment_id: int, solo_a: list[str] | None = None):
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
            sent = await notify_staff_new_booking(db, appt, solo_a)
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


@celery_app.task(name="app.tasks.reminders.notify_change_request", **RITENTATO)
def notify_change_request(self, appointment_id: int, solo_a: list[str] | None = None):
    """Avvisa lo staff di una richiesta di modifica dal portale."""
    _avviso_staff(self, "modifica", _async_notify_change_request, appointment_id, solo_a=solo_a)


async def _async_notify_change_request(appointment_id: int, solo_a: list[str] | None = None):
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
            if not await notify_staff_change_request(db, nuovo, vecchio, solo_a):
                log.error(
                    "nessun indirizzo dello staff a cui annunciare la richiesta di modifica",
                    extra={"id_appuntamento": appointment_id},
                )
    finally:
        await task_engine.dispose()


@celery_app.task(name="app.tasks.reminders.notify_client_cancellation", **RITENTATO)
def notify_client_cancellation(
    self, appointment_id: int, tipo: str = "confermato", solo_a: list[str] | None = None,
):
    """Avvisa lo staff che la cliente ha annullato o ritirato dal portale, o ha
    risposto a un orario proposto. Accettarlo non è un annullamento: niente
    notifica ai telefoni, che direbbe quello."""
    _avviso_staff(
        self, None if tipo == "proposta" else "annullamento",
        _async_notify_client_cancellation, appointment_id, tipo, solo_a=solo_a,
    )


async def _async_notify_client_cancellation(
    appointment_id: int, tipo: str, solo_a: list[str] | None = None,
):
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
            if not await notify_staff_client_cancellation(db, appt, tipo, solo_a):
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


@celery_app.task(name="app.tasks.reminders.send_gift_card", **RITENTATO)
def send_gift_card_task(self, gift_card_id: int):
    """Manda il buono al destinatario, appena la vendita è registrata."""
    try:
        _run_async(_async_send_gift_card(gift_card_id))
    except Exception as e:
        _ritenta(self, e)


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
            # Annullato mentre l'email era in coda, o fra un tentativo e l'altro.
            if not card or card.cancelled_at is not None:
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


# ── Ogni notte: registrazioni e codici abbandonati ─────────────────

@celery_app.task(name="app.tasks.reminders.pulisci_registrazioni")
def pulisci_registrazioni():
    """Cancella i dati di chi ha cominciato e non ha finito, dopo un mese."""
    _run_async(_async_pulisci_registrazioni())


async def _async_pulisci_registrazioni():
    from app.database import create_task_session_factory
    from app.services import operazioni
    from app.services.registrazioni_abbandonate import pulisci

    task_engine, session_factory = create_task_session_factory()
    try:
        async with session_factory() as db:
            conti = await pulisci(db)
            await operazioni.pulisci(db)
            await db.commit()
            log.info("registrazioni abbandonate pulite", extra=conti)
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
