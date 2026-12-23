"""
Notification orchestrator — single entry point for all client-facing messages.

Each event tries BOTH channels (email + WhatsApp) when contacts/config allow.
Failures on one channel never block the other.

For custom messages (admin Messaggi page), the caller picks the channel(s).
"""
import logging
from typing import Literal, Optional
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.models.booking_config import BookingConfig
from app.models.client import Client
from app.services.chat import finestra_aperta
from app.services.registro import invio
from app.utils import email as email_util
from app.utils import whatsapp as wa_util
from app.utils.tempo import adesso


Channel = Literal["email", "whatsapp", "both"]

log = logging.getLogger("nsh.notifiche")


class NonConsegnato(Exception):
    """C'era un canale da provare e non ne è riuscito nessuno: si ritenta.

    `mancanti` sono gli indirizzi rimasti senza, quando i destinatari sono più
    d'uno: agli altri l'avviso non va ripetuto.
    """

    def __init__(self, notifica: str, mancanti: Optional[list[str]] = None):
        super().__init__(f"{notifica}: non consegnato")
        self.mancanti = mancanti


def _fallita(notifica: str, canale: str, **campi) -> None:
    """Una notifica che non è partita.

    Prima erano `print()`: finivano sì nello stdout di Railway, ma senza
    livello — quindi invisibili a un filtro «mostrami gli errori» — senza data
    e senza modo di collegarle alla richiesta che le aveva generate.

    `exception` e non `error`: la riga da sola dice che l'email non è partita,
    lo stack dice *perché* (SMTP che rifiuta, quota Brevo finita, numero non
    in whitelist nel Sandbox Twilio), e senza il perché non si sa cosa fare.

    Nessun indirizzo e nessun numero fra i campi: per ritrovare la persona
    bastano gli id, e un log di notifiche fallite non deve diventare una
    rubrica.
    """
    log.exception(
        "notifica non inviata",
        extra={"notifica": notifica, "canale": canale, **campi},
    )


async def _get_config(db: AsyncSession) -> Optional[BookingConfig]:
    result = await db.execute(select(BookingConfig).limit(1))
    return result.scalar_one_or_none()


def _wa_enabled(cfg: Optional[BookingConfig]) -> bool:
    return bool(cfg and cfg.whatsapp_enabled)


async def avvisi_su_whatsapp(db: AsyncSession) -> bool:
    """Se rifiuto, annullamento e spostamento arrivano anche su WhatsApp.

    La stessa risposta per chi spedisce e per le schermate che lo promettono.
    """
    return wa_util.avvisi_cliente_accesi() and _wa_enabled(await _get_config(db))


# ── Per-event orchestrators ──────────────────────────────────────────

async def notify_booking_confirmation(db: AsyncSession, appointment) -> bool:
    """Sent when an appointment is confirmed (admin create or pending→confirmed).

    Returns whether it reached the client on at least one channel: the
    reminder holds off for an hour after a confirmation that actually arrived,
    and only then. Raises `NonConsegnato` when every channel tried failed.

    Nothing goes out for an appointment that has already happened. The salon
    records past visits from the admin side — filling in history, or confirming
    a request nobody got to in time — and every one of those rows would
    otherwise mail and message the client a confirmation for a date that has
    come and gone. Beyond the confusion, utility templates outside the 24-hour
    window are paid for, and a burst of unexpected messages is what gets a
    WhatsApp number reported.

    The guard lives here rather than in the endpoint so it holds for every
    caller, not just the one that prompted it.
    """
    if appointment.start_time < adesso():
        return False

    cfg = await _get_config(db)
    client = appointment.client
    if not client:
        return False
    consegnata = False
    with invio("conferma", client_id=client.id, appointment_id=appointment.id):
        consegnata = await _conferma(db, cfg, client, appointment)
    return consegnata


async def _conferma(db, cfg, client, appointment) -> bool:
    tentata = consegnata = False
    if client.email:
        tentata = True
        try:
            await email_util.send_booking_confirmation_email(appointment)
            consegnata = True
        except Exception:
            _fallita("conferma_prenotazione", "email", id_appuntamento=appointment.id)
    if _wa_enabled(cfg) and client.phone:
        tentata = True
        try:
            await wa_util.send_booking_confirmation(
                appointment, cfg,
                finestra_aperta=await finestra_aperta(db, client.phone),
            )
            consegnata = True
        except Exception:
            _fallita("conferma_prenotazione", "whatsapp", id_appuntamento=appointment.id)
    if tentata and not consegnata:
        raise NonConsegnato("conferma")
    return consegnata


async def notify_client_change(db: AsyncSession, appointment, tipo: str, prima=None, resta=None) -> bool:
    """Il salone ha rifiutato, annullato o spostato: lo sa anche la cliente.

    Email e WhatsApp, come conferma e promemoria (Lorenzo, 2026-12-20). Su
    WhatsApp solo quando Meta ha approvato i template, vedi
    `whatsapp.avvisi_cliente_accesi`. Chi non ha nessuno dei due va chiamata,
    e le schermate lo dicono a chi sta rifiutando.

    Come per la conferma, niente per un appuntamento già passato: si annulla
    anche per rimettere in ordine l'agenda di ieri. `prima` è l'orario che la
    cliente conosce. Solleva `NonConsegnato` se nessun canale è riuscito.
    """
    client = appointment.client
    if not client:
        return False
    conta = appointment.start_time if tipo == "spostamento" else (prima or appointment.start_time)
    if conta < adesso():
        return False
    tentata = consegnata = False
    with invio(tipo, client_id=client.id, appointment_id=appointment.id):
        if client.email:
            tentata = True
            try:
                if tipo == "rifiuto":
                    await email_util.send_rejected_email(appointment, resta)
                elif tipo == "annullamento":
                    await email_util.send_cancelled_email(appointment, prima or appointment.start_time)
                elif tipo == "proposta":
                    await email_util.send_proposal_email(appointment)
                else:
                    await email_util.send_moved_email(appointment, prima)
                consegnata = True
            except Exception:
                _fallita(tipo, "email", id_appuntamento=appointment.id)
        # Per la proposta non c'è un template approvato.
        if tipo != "proposta" and client.phone and await avvisi_su_whatsapp(db):
            tentata = True
            try:
                await wa_util.send_client_change(
                    appointment, tipo, prima=prima, resta=resta,
                    finestra_aperta=await finestra_aperta(db, client.phone),
                )
                consegnata = True
            except Exception:
                _fallita(tipo, "whatsapp", id_appuntamento=appointment.id)
    if tentata and not consegnata:
        raise NonConsegnato(tipo)
    return consegnata


async def notify_appointment_reminder(db: AsyncSession, appointment) -> bool:
    """Sent X hours before the appointment (cfg.whatsapp_reminder_hours).

    Ritorna se il promemoria è da considerarsi gestito: consegnato su almeno
    un canale, oppure nessun canale disponibile per quel cliente — in
    quel caso non c'è niente da ritentare. Ritorna `False` solo quando un
    canale è stato tentato ed è fallito: è il segnale a chi chiama di **non**
    segnare il promemoria come inviato, perché al giro dopo vale la pena
    riprovare.
    """
    cfg = await _get_config(db)
    client = appointment.client
    if not client:
        return True

    with invio("promemoria", client_id=client.id, appointment_id=appointment.id):
        return await _promemoria(db, cfg, client, appointment)


async def _promemoria(db, cfg, client, appointment) -> bool:
    tentato = consegnato = False
    if client.email:
        tentato = True
        try:
            await email_util.send_appointment_reminder(appointment)
            consegnato = True
        except Exception:
            _fallita("promemoria", "email", id_appuntamento=appointment.id)
    if _wa_enabled(cfg) and client.phone:
        tentato = True
        try:
            await wa_util.send_reminder_message(
                appointment, cfg,
                finestra_aperta=await finestra_aperta(db, client.phone),
            )
            consegnato = True
        except Exception:
            _fallita("promemoria", "whatsapp", id_appuntamento=appointment.id)

    return consegnato or not tentato


async def notify_staff_new_booking(
    db: AsyncSession, appointment, solo_a: Optional[list[str]] = None,
) -> list[str]:
    """Sent when a client books online — the request lands as `pending` and
    nobody in the salon is told unless this runs.

    Goes to everyone who can actually answer it: the admins, plus the
    collaborator the slot was booked with, since confirming is a `staff`-level
    action and not an admin-only one. Email only — WhatsApp reaches staff
    through the same Twilio Sandbox that only talks to numbers which have sent
    `join`, so it would be a channel that silently drops messages.

    Returns the addresses written to, so the caller can log an empty salon
    instead of assuming it worked. Raises `NonConsegnato` with the addresses
    that failed; the retry passes them back as `solo_a`.
    """
    sent: list[str] = []
    mancanti: list[str] = []
    for address in solo_a or await _indirizzi_staff(db, appointment.collaborator):
        try:
            with invio("avviso_nuova_prenotazione", appointment_id=appointment.id):
                await email_util.send_new_booking_staff_email(address, appointment)
            sent.append(address)
        except Exception:
            _fallita("nuova_prenotazione_staff", "email", id_appuntamento=appointment.id)
            mancanti.append(address)
    if mancanti:
        raise NonConsegnato("nuova_prenotazione_staff", mancanti)
    return sent


async def _indirizzi_staff(db: AsyncSession, *collaboratori) -> list[str]:
    """Gli admin attivi, più i collaboratori indicati — senza doppioni.

    Gli stessi destinatari della prenotazione nuova: chi può rispondere (la
    conferma è un'azione da staff) e chi si ritrova l'agenda cambiata.
    """
    from app.models.user import User, UserRole

    recipients: list[str] = []
    seen: set[str] = set()

    admins = await db.execute(
        select(User).where(User.role == UserRole.admin, User.is_active == True)  # noqa: E712
    )
    for user in admins.scalars().all():
        if user.email and user.email.lower() not in seen:
            seen.add(user.email.lower())
            recipients.append(user.email)

    for collab in collaboratori:
        # Chi non lavora più qui non riceve i dati delle clienti.
        if collab and collab.is_active and collab.email and collab.email.lower() not in seen:
            seen.add(collab.email.lower())
            recipients.append(collab.email)
    return recipients


async def notify_staff_change_request(
    db: AsyncSession, nuovo, vecchio, solo_a: Optional[list[str]] = None,
) -> list[str]:
    """Una cliente chiede di modificare un appuntamento confermato.

    Al collaboratore di prima e a quello di dopo, se sono diversi: uno perde
    un appuntamento, l'altro ne trova uno.
    """
    sent: list[str] = []
    mancanti: list[str] = []
    for address in solo_a or await _indirizzi_staff(db, vecchio.collaborator, nuovo.collaborator):
        try:
            with invio("avviso_modifica", appointment_id=nuovo.id):
                await email_util.send_change_request_staff_email(address, nuovo, vecchio)
            sent.append(address)
        except Exception:
            _fallita("richiesta_modifica_staff", "email", id_appuntamento=nuovo.id)
            mancanti.append(address)
    if mancanti:
        raise NonConsegnato("richiesta_modifica_staff", mancanti)
    return sent


async def notify_staff_client_cancellation(
    db: AsyncSession, appointment, tipo: str, solo_a: Optional[list[str]] = None,
) -> list[str]:
    """La cliente ha annullato o ritirato dal portale."""
    sent: list[str] = []
    mancanti: list[str] = []
    for address in solo_a or await _indirizzi_staff(db, appointment.collaborator):
        try:
            with invio("avviso_annullamento", appointment_id=appointment.id):
                await email_util.send_client_cancellation_staff_email(address, appointment, tipo)
            sent.append(address)
        except Exception:
            _fallita("annullamento_cliente_staff", "email", id_appuntamento=appointment.id)
            mancanti.append(address)
    if mancanti:
        raise NonConsegnato("annullamento_cliente_staff", mancanti)
    return sent


async def notify_waitlist(db: AsyncSession, iscrizione, testo: str = "") -> list[str]:
    """Si è liberato un posto per chi aspettava. Dice su quali canali è partito.

    Su WhatsApp solo se la cliente ha scritto da meno di 24 ore: un template
    per questo non c'è, e fuori dalla finestra il testo libero non arriva.
    """
    client, via = iscrizione.client, []
    servizio = iscrizione.service.name
    with invio("lista_attesa", client_id=client.id):
        if client.email:
            try:
                await email_util.send_waitlist_email(client, servizio, testo)
                via.append("email")
            except Exception:
                _fallita("lista_attesa", "email", id_cliente=client.id)
        if client.phone and _wa_enabled(await _get_config(db)) and await finestra_aperta(db, client.phone):
            try:
                await wa_util.send_custom_message_wa(client, " ".join(filter(None, [
                    f"Si è liberato un posto per {servizio}.", testo,
                    "Prenota dal sito o rispondi qui. New Style Hair",
                ])))
                via.append("whatsapp")
            except Exception:
                _fallita("lista_attesa", "whatsapp", id_cliente=client.id)
    return via


async def notify_birthday(db: AsyncSession, client) -> bool:
    """Auguri di compleanno, **solo per email**.

    WhatsApp è stato tolto di proposito, e non per un limite tecnico.

    Meta divide i template per categoria, e il prezzo segue la categoria. Un
    augurio che invita a passare in salone è **marketing**, non «utility»:
    costa parecchio di più di una conferma o di un promemoria, che sono
    transazionali. Sarebbe finito per essere il messaggio più caro che il
    salone manda, a fronte del minor valore pratico — nessuna cliente
    riorganizza la giornata per un augurio.

    L'augurio per email parte lo stesso e non costa niente.

    Vero se è partito: è ciò che fa saltare la cliente al giro dopo.
    """
    if not client.email:
        return False
    try:
        with invio("compleanno", client_id=client.id):
            await email_util.send_birthday_greeting(client)
        return True
    except Exception:
        _fallita("compleanno", "email", id_cliente=client.id)
        return False


async def notify_password_reset(
    email: str, first_name: str, reset_url: str, client_id: Optional[int] = None,
) -> None:
    """Link per reimpostare la password, **solo per email**.

    Riceve i testi e non le righe del database perché parte dopo la risposta,
    a sessione già chiusa. Se fallisce solleva: chi la chiama lo registra.

    Anche qui WhatsApp è stato tolto di proposito, per due ragioni che si
    sommano.

    La prima è che Meta i link dinamici nel corpo di un template non li vuole
    come variabile di testo: li vuole come pulsante con suffisso variabile.
    Un template così com'era scritto rischiava il rifiuto, e farlo passare
    avrebbe richiesto una forma diversa da quella che il codice sa mandare.

    La seconda è che non serviva: il reset **nasce** da una richiesta fatta
    sull'indirizzo email, e l'email è il canale che deve funzionare per
    forza. WhatsApp aggiungeva una copia dello stesso link su un canale in
    più, non una strada in più.
    """
    with invio("reset_password", client_id=client_id):
        await email_util.send_password_reset_email(email, first_name, reset_url)


async def notify_custom(
    db: AsyncSession,
    client,
    subject: str,
    body: str,
    channel: Channel = "both",
) -> tuple[Optional[bool], Optional[bool]]:
    """
    Send a custom message on the chosen channel(s).

    Returns (email, whatsapp): True partito, False provato e fallito, None non
    provato. Un invio fallito e una cliente senza recapito sono due cose
    diverse, e la pagina Messaggi le conta separate.
    """
    cfg = await _get_config(db)
    with invio("messaggio_manuale", client_id=client.id):
        return await _personalizzato(cfg, client, subject, body, channel)


async def _personalizzato(cfg, client, subject, body, channel) -> tuple[Optional[bool], Optional[bool]]:
    email_ok = None
    wa_ok = None

    if channel in ("email", "both") and client.email:
        try:
            await email_util.send_custom_message(client, subject, body)
            email_ok = True
        except Exception:
            email_ok = False
            _fallita("messaggio_manuale", "email", id_cliente=client.id)

    if channel in ("whatsapp", "both") and _wa_enabled(cfg) and client.phone:
        try:
            await wa_util.send_custom_message_wa(client, body)
            wa_ok = True
        except Exception:
            wa_ok = False
            _fallita("messaggio_manuale", "whatsapp", id_cliente=client.id)

    return email_ok, wa_ok
