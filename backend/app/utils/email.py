"""Email utility — Brevo HTTP API (preferred) with SMTP fallback."""
import base64
import logging
import html
import smtplib
import socket
from email.mime.base import MIMEBase
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from email import encoders
import httpx
from app.config import canale_assente, settings
from app.logging_config import maschera_email
from app.services.registro import html_in_testo, registra
from app.utils.tempo import ora_salone
from app.utils import calendario

#: Un allegato: nome del file, contenuto, tipo MIME.
Allegato = tuple[str, bytes, str]

log = logging.getLogger("nsh.email")

BREVO_ENDPOINT = "https://api.brevo.com/v3/smtp/email"


def esc(value) -> str:
    """Escape a value on its way into an HTML email body.

    Every message in this module is an f-string of HTML, so anything
    interpolated is markup until proven otherwise. Names and notes reach here
    from three places — the sign-up form, the booking form and the salon's own
    records — and the first of those is an unauthenticated stranger, which
    makes `/register` a way to post arbitrary HTML from our own verified sender
    to any address. So the rule is applied everywhere rather than at the one
    spot that is obviously dangerous, because the obvious spot moves.
    """
    return html.escape("" if value is None else str(value))


def _resolve_ipv4(host: str) -> str:
    """
    Return the IPv4 address for `host`.

    Railway containers resolve smtp.gmail.com to an IPv6 (AAAA) record but have
    no routable IPv6 egress, so the SMTP connection fails with
    "[Errno 101] Network is unreachable". Forcing IPv4 avoids this.
    """
    return socket.getaddrinfo(host, None, socket.AF_INET)[0][4][0]


async def _send_via_brevo(
    to: str, subject: str, html_body: str, allegati: list[Allegato] | None = None,
) -> str | None:
    """Send through Brevo's transactional email HTTP API (works behind SMTP blocks)."""
    payload = {
        "sender": {"name": settings.EMAILS_FROM_NAME, "email": settings.EMAILS_FROM_EMAIL},
        "to": [{"email": to}],
        "subject": subject,
        "htmlContent": html_body,
    }
    if allegati:
        # Brevo vuole il contenuto in base64 e ricava il tipo dall'estensione.
        payload["attachment"] = [
            {"name": nome, "content": base64.b64encode(contenuto).decode("ascii")}
            for nome, contenuto, _tipo in allegati
        ]
    headers = {
        "api-key": settings.BREVO_API_KEY,
        "Content-Type": "application/json",
        "accept": "application/json",
    }
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(BREVO_ENDPOINT, json=payload, headers=headers)
    if resp.status_code not in (200, 201, 202):
        raise RuntimeError(f"Brevo error {resp.status_code}: {resp.text}")
    try:
        return resp.json().get("messageId")
    except ValueError:
        return None


def _send_via_smtp(
    to: str, subject: str, html_body: str, allegati: list[Allegato] | None = None,
) -> None:
    """Fallback SMTP path (used for local dev; cloud hosts often block outbound SMTP)."""
    msg = MIMEMultipart("mixed" if allegati else "alternative")
    msg["Subject"] = subject
    msg["From"] = f"{settings.EMAILS_FROM_NAME} <{settings.EMAILS_FROM_EMAIL}>"
    msg["To"] = to
    msg.attach(MIMEText(html_body, "html"))
    for nome, contenuto, tipo in allegati or []:
        principale, sotto = tipo.split("/", 1)
        parte = MIMEBase(principale, sotto)
        parte.set_payload(contenuto)
        encoders.encode_base64(parte)
        parte.add_header("Content-Disposition", "attachment", filename=nome)
        msg.attach(parte)

    # Connect over IPv4 explicitly (Railway has no IPv6 egress) but keep the
    # hostname for TLS certificate verification via starttls.
    host_ipv4 = _resolve_ipv4(settings.SMTP_HOST)
    with smtplib.SMTP(host_ipv4, settings.SMTP_PORT, timeout=30) as server:
        server.ehlo(settings.SMTP_HOST)
        server.starttls()
        server.ehlo(settings.SMTP_HOST)
        server.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
        server.sendmail(settings.EMAILS_FROM_EMAIL, to, msg.as_string())


async def send_email(
    to: str, subject: str, html_body: str, allegati: list[Allegato] | None = None,
) -> None:
    """Spedisce e scrive nel registro dei messaggi, riuscito o no.

    Il registro ha il testo leggibile, non l'HTML: è quello che serve a chi
    cerca «cosa le abbiamo scritto», e decide `registro.TIPI_CON_TESTO` se
    conservarlo.
    """
    voce = dict(canale="email", destinatario=to, oggetto=subject, testo=html_in_testo(html_body))
    try:
        # Prefer Brevo HTTP API (HTTPS is not blocked on cloud hosts).
        if settings.BREVO_API_KEY:
            id_brevo = await _send_via_brevo(to, subject, html_body, allegati)
            await registra(**voce, stato="inviato", id_fornitore=id_brevo)
            return
        # Fallback to SMTP (e.g. local dev).
        if settings.SMTP_USER:
            _send_via_smtp(to, subject, html_body, allegati)
            await registra(**voce, stato="inviato")
            return
    except Exception as exc:
        await registra(**voce, stato="errore", errore=str(exc))
        raise
    await registra(**voce, stato="errore", errore="Nessun canale email configurato")
    # `WARNING` e non una riga informativa: qui non c'è nessuno stub, c'è
    # un'email che non parte. In locale è il comportamento voluto, in
    # produzione vuol dire che né Brevo né SMTP sono configurati e che ogni
    # conferma di prenotazione sta sparendo in silenzio — cioè un guasto
    # invisibile a chiunque non stia leggendo i log.
    log.warning(
        "nessun canale email configurato: messaggio non spedito",
        extra={"destinatario": maschera_email(to), "oggetto": subject},
    )
    canale_assente("email")


async def send_appointment_reminder(appointment) -> None:
    client = appointment.client
    if not client or not client.email:
        return
    collab = appointment.collaborator
    # `ora_salone` e non `strftime` diretto: `start_time` è un istante in UTC,
    # e scriverlo senza convertire annuncerebbe alla cliente un orario due ore
    # prima di quello che vede in agenda (una d'inverno).
    start = ora_salone(appointment.start_time).strftime("%d/%m/%Y alle %H:%M")
    collab_name = f"{collab.first_name} {collab.last_name}" if collab else "il tuo collaboratore"
    subject = f"Promemoria appuntamento – {start}"
    body = f"""
    <h2>New Style Hair</h2>
    <p>Ciao {esc(client.first_name)},</p>
    <p>Ti ricordiamo il tuo appuntamento <strong>{esc(start)}</strong> con <strong>{esc(collab_name)}</strong>.</p>
    <p>Se hai bisogno di cancellare o spostare, contattaci il prima possibile.</p>
    <p>A presto!</p>
    """
    await send_email(client.email, subject, body)


async def send_custom_message(client, subject: str, body: str) -> None:
    """Send a custom message to a client.

    NOTE: Currently email-only. To add SMS/WhatsApp: implement the provider
    call here using client.phone when no email is available.
    """
    if not client.email:
        # Solo l'id: il nome e il cognome della cliente in un log non servono
        # a niente che l'id non dica già, e questo file finisce in un sistema
        # di log che non è il database.
        log.info("cliente senza email: messaggio non inviato",
                 extra={"id_cliente": client.id})
        return
    # `{nome}` lo suggerisce la pagina Messaggi, per tutti e due i canali.
    subject = subject.replace("{nome}", client.first_name)
    body = body.replace("{nome}", client.first_name)
    # Escaped first, then newlines become breaks: staff write plain text in the
    # Messaggi page, so the line breaks are the only markup they mean to send.
    html_body = f"""
    <h2>New Style Hair</h2>
    <p>Ciao {esc(client.first_name)},</p>
    {esc(body).replace(chr(10), '<br>')}
    <p>A presto,<br><strong>New Style Hair</strong></p>
    """
    await send_email(client.email, subject, html_body)


async def send_birthday_greeting(client) -> None:
    """Send a birthday greeting to a client.

    Currently email-only. To add SMS/WhatsApp: implement the provider call
    here alongside (or instead of) the email, using client.phone.
    """
    if not client.email:
        # TODO: fallback to SMS/WhatsApp when a provider is configured
        log.info("cliente senza email: auguri non inviati",
                 extra={"id_cliente": client.id})
        return
    subject = "Tanti auguri di buon compleanno! – New Style Hair"
    body = f"""
    <h2>New Style Hair</h2>
    <p>Ciao {esc(client.first_name)},</p>
    <p>Tutto il team di <strong>New Style Hair</strong> ti augura un <strong>felice compleanno</strong>! 🎉</p>
    <p>Passa a trovarci: il tuo giorno speciale merita una coccola in più.</p>
    <p>A presto e ancora tanti auguri!</p>
    """
    await send_email(client.email, subject, body)


def _salva_nel_calendario(appointment) -> tuple[list[Allegato] | None, str]:
    """L'allegato e i pulsanti per il calendario, nella conferma e nello spostamento."""
    # Il calendario è un di più: se per qualunque motivo non si riesce a
    # preparare, la conferma parte lo stesso, senza.
    try:
        allegati = [("appuntamento.ics", calendario.file_ics(appointment), "text/calendar")]
        # Due pulsanti, per calendario e non per dispositivo: chi usa
        # Google Calendar (anche su iPhone) prende il secondo, tutti gli
        # altri il primo. L'allegato resta per chi lo apre dalla mail.
        pulsante = (
            "display:inline-block;margin:0 8px 8px 0;padding:10px 16px;background:#2b2622;"
            "color:#ffffff;text-decoration:none;border-radius:4px"
        )
        salva = (
            "<p>Salvala nel tuo calendario:</p>"
            f'<p><a href="{esc(calendario.link_ics(appointment))}" style="{pulsante}">'
            "Calendario del telefono o del computer</a>"
            f'<a href="{esc(calendario.link_google(appointment))}" style="{pulsante}">'
            "Google Calendar</a></p>"
        )
    except Exception:
        log.exception("evento del calendario non preparato", extra={"id_appuntamento": getattr(appointment, "id", None)})
        allegati, salva = None, ""
    return allegati, salva


async def send_booking_confirmation_email(appointment) -> None:
    """Email confirmation sent immediately when an appointment is confirmed."""
    client = appointment.client
    if not client or not client.email:
        return
    collab = appointment.collaborator
    # `ora_salone` e non `strftime` diretto: `start_time` è un istante in UTC,
    # e scriverlo senza convertire annuncerebbe alla cliente un orario due ore
    # prima di quello che vede in agenda (una d'inverno).
    start = ora_salone(appointment.start_time).strftime("%d/%m/%Y alle %H:%M")
    collab_name = f"{collab.first_name} {collab.last_name}" if collab else "il collaboratore"
    subject = f"Prenotazione confermata – {start}"
    # Una richiesta di cambio confermata: chi aveva salvato il vecchio
    # orario nel calendario se lo ritroverebbe accanto al nuovo.
    vecchio = (
        "<p>Se avevi salvato nel calendario l'orario precedente, cancellalo: "
        "vale questo.</p>"
        if getattr(appointment, "replaces_appointment_id", None) else ""
    )
    allegati, salva = _salva_nel_calendario(appointment)
    body = f"""
    <h2>New Style Hair</h2>
    <p>Ciao {esc(client.first_name)},</p>
    <p>La tua prenotazione è <strong>confermata</strong>:</p>
    <ul>
      <li>Data: <strong>{esc(start)}</strong></li>
      <li>Con: <strong>{esc(collab_name)}</strong></li>
    </ul>
    {salva}
    {vecchio}
    <p>Ti aspettiamo!</p>
    """
    await send_email(client.email, subject, body, allegati=allegati)


async def send_new_booking_staff_email(to_email: str, appointment) -> None:
    """Tell the salon that a client booked online and is waiting for an answer.

    This is the only message in this module that goes to staff rather than to a
    client, and the only one carrying text a stranger typed: the client's own
    name and notes. Everything interpolated here is escaped, because the
    recipient is an inbox we control and an unescaped `<a href>` in a booking
    note would be a phishing link with the salon's own sender on it.
    """
    client = appointment.client
    collab = appointment.collaborator
    # `ora_salone` e non `strftime` diretto: `start_time` è un istante in UTC,
    # e scriverlo senza convertire annuncerebbe alla cliente un orario due ore
    # prima di quello che vede in agenda (una d'inverno).
    start = ora_salone(appointment.start_time).strftime("%d/%m/%Y alle %H:%M")

    client_name = f"{client.first_name} {client.last_name}" if client else "Cliente sconosciuto"
    collab_name = f"{collab.first_name} {collab.last_name}" if collab else "—"
    services = " + ".join(
        s.service.name for s in appointment.appointment_services if s.service
    ) or "—"

    e = esc
    rows = [
        f"<li>Cliente: <strong>{e(client_name)}</strong></li>",
        f"<li>Quando: <strong>{e(start)}</strong></li>",
        f"<li>Con: <strong>{e(collab_name)}</strong></li>",
        f"<li>Servizi: <strong>{e(services)}</strong></li>",
    ]
    if client and client.phone:
        rows.insert(1, f"<li>Telefono: <strong>{e(client.phone)}</strong></li>")

    note_block = (
        f"<p>Note del cliente: <em>{e(appointment.notes)}</em></p>"
        if appointment.notes else ""
    )
    pending_url = f"{settings.FRONTEND_URL.rstrip('/')}/admin/appointments/pending"

    subject = f"Nuova prenotazione online – {start} – {client_name}"
    body = f"""
    <h2>New Style Hair</h2>
    <p><strong>Nuova prenotazione online</strong>, in attesa di conferma.</p>
    <ul>{''.join(rows)}</ul>
    {note_block}
    <p><a href="{e(pending_url)}">Apri le richieste in attesa</a></p>
    <p>Il cliente non riceve conferma finché la richiesta non viene accettata.</p>
    """
    await send_email(to_email, subject, body)


def _riepilogo_staff(appointment) -> tuple[str, str, str, str]:
    """Quando, con chi, cosa — già pronti e escapati, per le email allo staff."""
    collab = appointment.collaborator
    quando = ora_salone(appointment.start_time).strftime("%d/%m/%Y alle %H:%M")
    con = f"{collab.first_name} {collab.last_name}" if collab else "—"
    servizi = " + ".join(
        s.service.name for s in appointment.appointment_services if s.service
    ) or "—"
    client = appointment.client
    nome = f"{client.first_name} {client.last_name}" if client else "Cliente sconosciuto"
    return esc(quando), esc(con), esc(servizi), nome


async def send_change_request_staff_email(to_email: str, nuovo, vecchio) -> None:
    """Una cliente chiede di modificare un appuntamento confermato (2026-10-13).

    Il «prima» e il «dopo» uno accanto all'altro: è quello che serve per
    decidere, e che altrimenti andrebbe ricostruito dal calendario. E detto
    chiaro che l'originale vale finché non si accetta — se si rifiuta, la
    cliente tiene il posto che aveva.
    """
    q_prima, con_prima, serv_prima, nome = _riepilogo_staff(vecchio)
    q_dopo, con_dopo, serv_dopo, _ = _riepilogo_staff(nuovo)
    client = nuovo.client
    telefono = (
        f"<p>Telefono: <strong>{esc(client.phone)}</strong></p>" if client and client.phone else ""
    )
    nota = (
        f"<p>Note del cliente: <em>{esc(nuovo.notes)}</em></p>" if nuovo.notes else ""
    )
    pending_url = f"{settings.FRONTEND_URL.rstrip('/')}/admin/appointments/pending"
    subject = f"Richiesta di modifica – {ora_salone(vecchio.start_time).strftime('%d/%m/%Y %H:%M')} – {nome}"
    body = f"""
    <h2>New Style Hair</h2>
    <p><strong>{esc(nome)}</strong> chiede di modificare un appuntamento confermato.</p>
    {telefono}
    <table cellpadding="6" style="border-collapse:collapse">
      <tr><th></th><th align="left">Prima</th><th align="left">Dopo</th></tr>
      <tr><td>Quando</td><td>{q_prima}</td><td><strong>{q_dopo}</strong></td></tr>
      <tr><td>Con</td><td>{con_prima}</td><td><strong>{con_dopo}</strong></td></tr>
      <tr><td>Servizi</td><td>{serv_prima}</td><td><strong>{serv_dopo}</strong></td></tr>
    </table>
    {nota}
    <p><a href="{esc(pending_url)}">Apri le richieste in attesa</a></p>
    <p>L'appuntamento attuale resta valido finché la modifica non viene accettata.
    Se la rifiuti, la cliente mantiene quello di prima.</p>
    """
    await send_email(to_email, subject, body)


TIPI_ANNULLAMENTO = ("confermato", "richiesta", "modifica")


async def send_client_cancellation_staff_email(to_email: str, appointment, tipo: str) -> None:
    """La cliente ha annullato dal portale, o ritirato una richiesta (2026-10-13).

    Tre casi con parole diverse, perché per il salone non pesano uguale: un
    appuntamento confermato annullato libera un posto in agenda; una
    richiesta ritirata o una modifica ritirata no.
    """
    quando, con, servizi, nome = _riepilogo_staff(appointment)
    if tipo == "modifica":
        titolo = "ha ritirato la richiesta di modifica"
        coda = "L'appuntamento originale resta confermato."
    elif tipo == "richiesta":
        titolo = "ha ritirato una richiesta di prenotazione non ancora confermata"
        coda = "Non serve più rispondere: l'orario è di nuovo libero."
    elif tipo == "proposta":
        titolo = "ha accettato il nuovo orario proposto"
        coda = "L'appuntamento è confermato."
    elif tipo == "proposta_rifiutata":
        titolo = "non ha accettato il nuovo orario proposto"
        coda = "L'appuntamento è annullato."
    else:
        titolo = "ha annullato un appuntamento confermato"
        coda = "L'orario è di nuovo libero in agenda."
    client = appointment.client
    telefono = (
        f"<li>Telefono: <strong>{esc(client.phone)}</strong></li>" if client and client.phone else ""
    )
    esito = "Orario accettato" if tipo == "proposta" else "Annullato"
    subject = f"{esito} dalla cliente – {ora_salone(appointment.start_time).strftime('%d/%m/%Y %H:%M')} – {nome}"
    body = f"""
    <h2>New Style Hair</h2>
    <p><strong>{esc(nome)}</strong> {titolo} dal portale.</p>
    <ul>
      {telefono}
      <li>Quando: <strong>{quando}</strong></li>
      <li>Con: <strong>{con}</strong></li>
      <li>Servizi: <strong>{servizi}</strong></li>
    </ul>
    <p>{coda}</p>
    """
    await send_email(to_email, subject, body)


async def send_password_reset_email(to_email: str, first_name: str, reset_url: str) -> None:
    """Email containing the password reset link."""
    subject = "Reset password – New Style Hair"
    body = f"""
    <h2>New Style Hair</h2>
    <p>Ciao {esc(first_name)},</p>
    <p>Hai richiesto il reset della password. Clicca sul link qui sotto per impostarne una nuova:</p>
    <p><a href="{esc(reset_url)}">{esc(reset_url)}</a></p>
    <p>Il link è valido per 2 ore. Se non hai richiesto tu il reset, ignora questa email.</p>
    """
    await send_email(to_email, subject, body)


def _come_si_dice(momento) -> str:
    return ora_salone(momento).strftime("%d/%m/%Y alle %H:%M")


def _motivo(appointment) -> str:
    testo = (appointment.rejection_reason or "").strip()
    return f"<p>Motivo: <em>{esc(testo)}</em></p>" if testo else ""


def _per_prenotare() -> str:
    url = f"{settings.FRONTEND_URL.rstrip('/')}/booking"
    return (
        f'<p>Per scegliere un altro orario: <a href="{esc(url)}">{esc(url)}</a>, '
        "oppure chiama il salone.</p>"
    )


async def send_rejected_email(appointment, resta=None) -> None:
    """Il salone non accetta una richiesta (2026-12-20).

    Prima non partiva niente: chi aveva prenotato senza account non lo veniva
    a sapere, chi ce l'ha lo scopriva riaprendo il portale.

    `resta` è l'appuntamento confermato che la cliente voleva cambiare: in
    quel caso la notizia più importante è che il posto ce l'ha ancora.
    """
    client = appointment.client
    quando = _come_si_dice(appointment.start_time)
    if resta is not None:
        fermo = _come_si_dice(resta.start_time)
        subject = f"Modifica non accettata, resta l'appuntamento del {fermo} – New Style Hair"
        testo = f"""
    <p>Non possiamo spostare il tuo appuntamento al <strong>{esc(quando)}</strong>, come avevi chiesto.</p>
    {_motivo(appointment)}
    <p><strong>Resta valido quello del {esc(fermo)}</strong>: ti aspettiamo.</p>
    <p>Se non puoi venire, chiama il salone.</p>"""
    else:
        subject = f"Richiesta non accettata – {quando} – New Style Hair"
        testo = f"""
    <p>Purtroppo non possiamo accettare la tua richiesta per il <strong>{esc(quando)}</strong>.</p>
    {_motivo(appointment)}
    {_per_prenotare()}"""
    await send_email(client.email, subject, f"""
    <h2>New Style Hair</h2>
    <p>Ciao {esc(client.first_name)},</p>{testo}
    """)


async def send_cancelled_email(appointment, quando) -> None:
    """Il salone annulla un appuntamento confermato (2026-12-20).

    `quando` è l'orario che la cliente conosce: può essere diverso da
    `start_time`, se l'appuntamento era stato appena spostato.
    """
    client = appointment.client
    detto = _come_si_dice(quando)
    await send_email(client.email, f"Appuntamento annullato – {detto} – New Style Hair", f"""
    <h2>New Style Hair</h2>
    <p>Ciao {esc(client.first_name)},</p>
    <p>Il tuo appuntamento del <strong>{esc(detto)}</strong> è stato <strong>annullato</strong> dal salone.</p>
    {_motivo(appointment)}
    {_per_prenotare()}
    <p>Se l'avevi salvato nel calendario, cancellalo.</p>
    """)


async def send_proposal_email(appointment) -> None:
    """Il salone propone un altro orario: decide lei, dal portale."""
    client = appointment.client
    url = f"{settings.FRONTEND_URL.rstrip('/')}/booking/account"
    await send_email(client.email, "Ti proponiamo un altro orario – New Style Hair", f"""
    <h2>New Style Hair</h2>
    <p>Ciao {esc(client.first_name)},</p>
    <p>Per l'appuntamento del {esc(_come_si_dice(appointment.start_time))} ti proponiamo un altro
       orario: <strong>{esc(_come_si_dice(appointment.alternative_time))}</strong>.</p>
    <p>Accettalo o rifiutalo dalla <a href="{esc(url)}">tua pagina</a>, oppure chiama il salone.
       Finché non rispondi il posto non è confermato.</p>
    """)


async def send_moved_email(appointment, prima) -> None:
    """Il salone sposta un appuntamento confermato (2026-12-20)."""
    client = appointment.client
    collab = appointment.collaborator
    nuovo = _come_si_dice(appointment.start_time)
    con = f"<li>Con: <strong>{esc(f'{collab.first_name} {collab.last_name}')}</strong></li>" if collab else ""
    allegati, salva = _salva_nel_calendario(appointment)
    await send_email(client.email, f"Appuntamento spostato al {nuovo} – New Style Hair", f"""
    <h2>New Style Hair</h2>
    <p>Ciao {esc(client.first_name)},</p>
    <p>Il tuo appuntamento del {esc(_come_si_dice(prima))} è stato <strong>spostato</strong>:</p>
    <ul>
      <li>Nuova data: <strong>{esc(nuovo)}</strong></li>
      {con}
    </ul>
    {salva}
    <p>Se avevi salvato nel calendario l'orario precedente, cancellalo: vale questo.</p>
    <p>Se il nuovo orario non ti va bene, chiama il salone.</p>
    """, allegati=allegati)


async def send_waitlist_email(client, servizio: str, testo: str = "") -> None:
    """Si è liberato un posto per un servizio che la cliente aspettava."""
    aggiunta = f"<p>{esc(testo)}</p>" if testo else ""
    url = f"{settings.FRONTEND_URL.rstrip('/')}/booking"
    await send_email(client.email, f"Si è liberato un posto per {servizio} – New Style Hair", f"""
    <h2>New Style Hair</h2>
    <p>Ciao {esc(client.first_name)},</p>
    <p>ti eri messa in lista d'attesa per <strong>{esc(servizio)}</strong>: si è liberato un posto.</p>
    {aggiunta}
    <p>Prenota da <a href="{esc(url)}">{esc(url)}</a> o chiama il salone. Il posto non è
       riservato: vale per chi prenota prima.</p>
    """)


async def send_verification_code_email(
    to_email: str, code: str, ttl_minutes: int
) -> None:
    """Email carrying the sign-up confirmation code.

    Senza il nome: a questo punto l'indirizzo non è dimostrato, e un nome
    scritto da chiunque farebbe della mail del salone un modo di mandare un
    messaggio proprio a qualcun altro.
    """
    subject = "Conferma il tuo indirizzo – New Style Hair"
    body = f"""
    <h2>New Style Hair</h2>
    <p>Ciao,</p>
    <p>Per completare la registrazione inserisci questo codice:</p>
    <p style="font-size:28px;font-weight:bold;letter-spacing:6px">{esc(code)}</p>
    <p>Il codice è valido per {ttl_minutes} minuti.</p>
    <p>Se non hai richiesto tu la registrazione, ignora questa email:
       senza il codice l'account non viene attivato.</p>
    """
    await send_email(to_email, subject, body)


async def send_gift_card_email(gift_card) -> None:
    """Il buono regalo, all'indirizzo di chi lo riceve.

    Va al destinatario e non a chi paga: è la parte della richiesta che Flavia
    ha sottolineato. Chi compra il regalo esce dal salone con la ricevuta; chi
    lo riceve deve trovarsi in casella il codice, il valore e la scadenza,
    perché sono le tre cose che gli servono per usarlo.

    Il codice è scritto in grande e spaziato per la stessa ragione per cui è
    generato senza `0`, `O`, `1` e `I`: viene ricopiato a mano al banco.
    """
    da = getattr(gift_card, "purchaser_name", None)
    dedica = getattr(gift_card, "message", None)
    scadenza = gift_card.expires_at.strftime("%d/%m/%Y")

    subject = "Hai ricevuto un buono regalo – New Style Hair"
    body = f"""
    <h2>New Style Hair</h2>
    <p>Ciao {esc(gift_card.recipient_name)},</p>
    <p>{'<strong>' + esc(da) + '</strong> ha pensato a te: hai' if da else 'Hai'}
       un buono regalo da spendere in salone.</p>
    <p style="font-size:32px;font-weight:bold">€{float(gift_card.initial_amount):.2f}</p>
    <p>Il tuo codice:</p>
    <p style="font-size:24px;font-weight:bold;letter-spacing:4px">{esc(gift_card.code)}</p>
    {f'<p style="font-style:italic">«{esc(dedica)}»</p>' if dedica else ''}
    <p>Presentalo in salone: puoi usarlo in una volta sola o un po' per volta,
       finché il credito non finisce.</p>
    <p>Valido fino al <strong>{esc(scadenza)}</strong>.</p>
    <p>Per prenotare: {esc(settings.FRONTEND_URL)}</p>
    """
    await send_email(gift_card.recipient_email, subject, body)
