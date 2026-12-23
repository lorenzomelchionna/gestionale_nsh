"""WhatsApp messaging via Twilio REST API (no twilio SDK needed — uses httpx)."""
import json
import logging
import re
import httpx
from app.config import canale_assente, settings
from app.logging_config import maschera_telefono
from app.services.registro import registra
from app.utils.tempo import ora_salone

log = logging.getLogger("nsh.whatsapp")

# Default message templates (used when BookingConfig fields are NULL)
DEFAULT_BOOKING_MESSAGE = (
    "Ciao {nome}! La tua prenotazione da New Style Hair è confermata "
    "per il {data} alle {ora} con {collaboratore}. A presto! 💇"
)
DEFAULT_REMINDER_MESSAGE = (
    "Ciao {nome}! Ti ricordiamo il tuo appuntamento da New Style Hair "
    "il {data} alle {ora} con {collaboratore}. A presto! 💇"
)


#: Le variabili ammesse nei due messaggi personalizzabili.
VARIABILI = ("nome", "data", "ora", "collaboratore")
_VARIABILE = re.compile(r"\{(" + "|".join(VARIABILI) + r")\}")


def graffe_sbagliate(testo: str) -> bool:
    """Vero se, tolte le variabili ammesse, resta una graffa («{nome!», «{}»)."""
    return any(g in _VARIABILE.sub("", testo) for g in "{}")


# Il corpo dei due template **così come Meta li ha approvati**, parola per
# parola, con i segnaposto di Meta. Servono quando la cliente ha scritto da
# poco: lì lo stesso testo può partire come messaggio libero, che costa la
# sola tariffa Twilio (~0,005 $) invece del template (~0,035 $). Copiati dalla
# Content API di Twilio il 2026-11-11: se un template viene modificato e
# riapprovato, va cambiato anche qui, o la cliente riceverebbe due testi
# diversi a seconda di quando ha scritto l'ultima volta.
#
# Non i messaggi personalizzabili da Impostazioni (`DEFAULT_*`): col template
# configurato quelli non partono mai, e usarli qui farebbe arrivare alla
# stessa cliente un testo diverso solo perché ha scritto ieri.
TESTO_APPROVATO_CONFERMA = (
    "Ciao {{1}}! La tua prenotazione da New Style Hair è confermata "
    "per il {{2}} alle {{3}} con {{4}}. A presto!"
)
TESTO_APPROVATO_PROMEMORIA = (
    "Ciao {{1}}! Ti ricordiamo il tuo appuntamento da New Style Hair "
    "il {{2}} alle {{3}} con {{4}}. A presto!"
)

# I quattro avvisi del 2026-12-20, approvati da Meta il 2026-12-22. Annullamento
# e spostamento sono stati approvati con uno spazio in più («Ciao {{1}} , il
# tuo…»): qui non c'è di proposito, è un refuso da togliere quando si rifanno.
# Il motivo scritto dal salone non c'è: è testo libero, e sta nell'email.
TESTO_APPROVATO_RIFIUTO = (
    "Ciao {{1}}, non possiamo accettare la tua richiesta per il {{2}} alle {{3}}. "
    "Puoi scegliere un altro orario dal sito o chiamarci."
)
TESTO_APPROVATO_MODIFICA_RIFIUTATA = (
    "Ciao {{1}}, non possiamo spostare il tuo appuntamento al {{2}} alle {{3}}. "
    "Resta valido quello del {{4}} alle {{5}}: ti aspettiamo. Se non puoi venire, chiamaci."
)
TESTO_APPROVATO_ANNULLAMENTO = (
    "Ciao {{1}}, il tuo appuntamento del {{2}} alle {{3}} è stato annullato dal salone. "
    "Per fissarne un altro prenota dal sito o chiamaci."
)
TESTO_APPROVATO_SPOSTAMENTO = (
    "Ciao {{1}}, il tuo appuntamento è stato spostato al {{2}} alle {{3}} con {{4}}. "
    "Se non ti va bene, chiamaci."
)


def _compila(approvato: str, variabili: dict[str, str]) -> str:
    """Riempie `{{1}}`, `{{2}}`… come farebbe Meta col template.

    Una passata sola con `re.sub`, non una `replace` per variabile: un nome
    che contenesse `{{2}}` verrebbe altrimenti riscritto dalla sostituzione
    successiva.
    """
    return re.sub(r"\{\{(\d+)\}\}", lambda m: variabili.get(m.group(1), m.group(0)), approvato)


def _is_configured() -> bool:
    return bool(settings.TWILIO_ACCOUNT_SID and settings.TWILIO_AUTH_TOKEN and settings.TWILIO_WHATSAPP_FROM)


def _render(template: str | None, default: str, **kwargs) -> str:
    """Il testo con le variabili riempite.

    Un testo con le graffe sbagliate non deve fermare i messaggi: le
    Impostazioni non lo salvano più, ma se c'è già parte quello predefinito.
    """
    tpl = template or default
    if graffe_sbagliate(tpl):
        log.warning("testo WhatsApp con le graffe sbagliate: uso quello predefinito")
        tpl = default
    return _VARIABILE.sub(lambda m: str(kwargs[m.group(1)]), tpl)


async def _invia(
    to_phone: str,
    contenuto: dict[str, str],
    *,
    testo: str | None = None,
    formato: str = "testo_libero",
) -> None:
    """Parte comune fra testo libero e template: configurazione, numero, POST.

    `contenuto` porta la sola differenza fra i due — `Body` per il testo
    libero, `ContentSid` più `ContentVariables` per un template approvato.

    `testo` e `formato` servono solo al registro dei messaggi: per un template
    il testo che la cliente legge non viaggia nella richiesta, lo si ricostruisce
    da quello approvato.
    """
    if not _is_configured():
        await registra(
            canale="whatsapp", destinatario=to_phone, stato="errore",
            testo=testo, formato=formato, errore="Twilio non configurato",
        )
        # Il testo del messaggio non entra nel log: contiene il nome della
        # cliente e l'orario del suo appuntamento, cioè esattamente i dati che
        # i log non devono duplicare. Che il messaggio non sia partito si vede
        # lo stesso, ed è l'unica informazione azionabile.
        log.warning(
            "Twilio non configurato: messaggio WhatsApp non inviato",
            extra={"destinatario": maschera_telefono(to_phone)},
        )
        canale_assente("WhatsApp")
        return

    # Normalize phone: strip non-digits except leading +
    phone = to_phone.strip()
    if not phone.startswith("+"):
        phone = "+" + phone

    url = f"https://api.twilio.com/2010-04-01/Accounts/{settings.TWILIO_ACCOUNT_SID}/Messages.json"
    dati = {"From": settings.TWILIO_WHATSAPP_FROM, "To": f"whatsapp:{phone}", **contenuto}
    if settings.TWILIO_STATUS_CALLBACK_URL:
        dati["StatusCallback"] = settings.TWILIO_STATUS_CALLBACK_URL
    try:
        async with httpx.AsyncClient() as client:
            resp = await client.post(
                url,
                auth=(settings.TWILIO_ACCOUNT_SID, settings.TWILIO_AUTH_TOKEN),
                data=dati,
                timeout=10.0,
            )
    except Exception as exc:
        await registra(
            canale="whatsapp", destinatario=phone, stato="errore",
            testo=testo, formato=formato, errore=f"Twilio irraggiungibile: {exc}",
        )
        raise
    if resp.status_code not in (200, 201):
        await registra(
            canale="whatsapp", destinatario=phone, stato="errore",
            testo=testo, formato=formato, errore=f"Twilio {resp.status_code}: {resp.text}",
        )
        raise RuntimeError(f"Twilio error {resp.status_code}: {resp.text}")
    # Il SID serve solo al registro: una risposta che non si legge non deve
    # far sembrare fallito un messaggio che Twilio ha accettato.
    try:
        sid = resp.json().get("sid")
    except Exception:
        sid = None
    await registra(
        canale="whatsapp", destinatario=phone, stato="inviato",
        testo=testo, formato=formato, id_fornitore=sid,
    )


async def send_whatsapp(to_phone: str, message: str) -> None:
    """
    Manda testo libero via Twilio.

    **Vale solo dentro la finestra di 24 ore** da un messaggio della cliente.
    Fuori, WhatsApp lo rifiuta (errore 63016) e serve un template approvato:
    vedi `send_whatsapp_template`. Le risposte dalla pagina Chat stanno dentro
    la finestra per definizione — esistono perché la cliente ha scritto — ed è
    l'unico posto in cui questa funzione va chiamata da sola.

    `to_phone` in E.164 (es. '+393331234567'). Se Twilio non è configurato,
    scrive un avviso e non manda niente.
    """
    await _invia(to_phone, {"Body": message}, testo=message, formato="testo_libero")


async def send_whatsapp_template(
    to_phone: str,
    content_sid: str,
    variabili: dict[str, str],
    *,
    ripiego: str,
    approvato: str | None = None,
    finestra_aperta: bool = False,
) -> None:
    """
    Manda un template approvato da Meta.

    È la forma obbligatoria per i messaggi che **parte il salone**: conferme,
    promemoria, auguri, reset password. Quelli arrivano a freddo, quindi quasi
    sempre fuori dalla finestra di 24 ore.

    `variabili` sono posizionali, come vuole Meta: `{"1": "Giulia", "2": ...}`
    riempie `{{1}}`, `{{2}}` nel testo approvato. L'ordine è quello con cui il
    template è stato scritto, quindi cambiare il template senza cambiare qui
    sposta i valori nei posti sbagliati — è il motivo per cui ogni chiamata
    costruisce il dizionario per esteso invece di passare una lista.

    **`ripiego` non è una rete di sicurezza per la produzione.** Serve finché
    `content_sid` è vuoto, cioè in Sandbox e nel tempo in cui Meta sta ancora
    approvando: lì il testo libero funziona e permette di provare tutto il
    percorso. In produzione, senza template, quel testo verrebbe rifiutato da
    WhatsApp — il ripiego non lo salva, lo fa solo fallire con un errore
    parlante invece che con un `None` silenzioso.

    **`finestra_aperta` con `approvato`** manda il testo del template come
    messaggio libero. Lo decide chi chiama, che ha il database: vero solo se
    la cliente ha scritto al salone da meno di 24 ore (vedi
    `services.chat.finestra_aperta`). La cliente legge le stesse parole; il
    salone paga ~0,005 $ invece di ~0,035 $.
    """
    if content_sid and finestra_aperta and approvato:
        log.info(
            "cliente in finestra: template mandato come testo libero",
            extra={
                "destinatario": maschera_telefono(to_phone),
                "motivo": "finestra_aperta",
            },
        )
        await send_whatsapp(to_phone, _compila(approvato, variabili))
        return

    if not content_sid:
        log.info(
            "nessun template configurato: invio come testo libero",
            extra={
                "destinatario": maschera_telefono(to_phone),
                # Il testo no, il *perché* sì: senza questa riga un salone che
                # ha dimenticato di configurare un SID dopo l'approvazione se
                # ne accorge solo quando le clienti smettono di ricevere.
                "motivo": "content_sid_assente",
            },
        )
        await send_whatsapp(to_phone, ripiego)
        return

    await _invia(
        to_phone,
        {
            "ContentSid": content_sid,
            "ContentVariables": json.dumps(variabili, ensure_ascii=False),
        },
        testo=_compila(approvato, variabili) if approvato else None,
        formato="template",
    )


async def send_verification_code_whatsapp(to_phone: str, code: str) -> None:
    """Il codice di conferma numero, sul template Authentication.

    A differenza degli altri due template, questo non prende `{{2}}`/`{{3}}`
    ecc.: per un template Authentication Meta preimposta l'intero corpo, e
    l'unica variabile ammessa è il codice stesso — la scadenza (15 minuti,
    la stessa di `verification_codes.CODE_TTL_MINUTES`) è già scritta nel
    template approvato (`code_expiration_minutes`), non va ripetuta qui.

    Il ripiego a testo libero non dovrebbe mai partire in produzione — il
    template è approvato — ma resta un errore parlante se qualcuno
    dimentica di impostare `TWILIO_TEMPLATE_VERIFICA` dopo un deploy,
    invece di un mancato invio silenzioso.
    """
    await send_whatsapp_template(
        to_phone,
        settings.TWILIO_TEMPLATE_VERIFICA,
        {"1": code},
        ripiego=f"Il tuo codice di verifica New Style Hair è {code}",
    )


async def send_booking_confirmation(appointment, cfg, *, finestra_aperta: bool = False) -> None:
    """Send booking confirmation WhatsApp message."""
    client = appointment.client
    if not client or not client.phone:
        return

    collab = appointment.collaborator
    collab_name = f"{collab.first_name} {collab.last_name}" if collab else "il collaboratore"
    # L'orario del salone, non l'istante grezzo: `start_time` è in UTC, e
    # scriverlo senza convertire manderebbe alla cliente un orario due ore
    # prima di quello in agenda (una d'inverno).
    start = ora_salone(appointment.start_time)
    message = _render(
        cfg.whatsapp_booking_message,
        DEFAULT_BOOKING_MESSAGE,
        nome=client.first_name,
        data=start.strftime("%d/%m/%Y"),
        ora=start.strftime("%H:%M"),
        collaboratore=collab_name,
    )
    await send_whatsapp_template(
        client.phone,
        settings.TWILIO_TEMPLATE_CONFERMA,
        {
            "1": client.first_name,
            "2": start.strftime("%d/%m/%Y"),
            "3": start.strftime("%H:%M"),
            "4": collab_name,
        },
        ripiego=message,
        approvato=TESTO_APPROVATO_CONFERMA,
        finestra_aperta=finestra_aperta,
    )


async def send_reminder_message(appointment, cfg, *, finestra_aperta: bool = False) -> None:
    """Send reminder WhatsApp message before appointment."""
    client = appointment.client
    if not client or not client.phone:
        return

    collab = appointment.collaborator
    collab_name = f"{collab.first_name} {collab.last_name}" if collab else "il collaboratore"
    # L'orario del salone, non l'istante grezzo: `start_time` è in UTC, e
    # scriverlo senza convertire manderebbe alla cliente un orario due ore
    # prima di quello in agenda (una d'inverno).
    start = ora_salone(appointment.start_time)
    message = _render(
        cfg.whatsapp_reminder_message,
        DEFAULT_REMINDER_MESSAGE,
        nome=client.first_name,
        data=start.strftime("%d/%m/%Y"),
        ora=start.strftime("%H:%M"),
        collaboratore=collab_name,
    )
    await send_whatsapp_template(
        client.phone,
        settings.TWILIO_TEMPLATE_PROMEMORIA,
        {
            "1": client.first_name,
            "2": start.strftime("%d/%m/%Y"),
            "3": start.strftime("%H:%M"),
            "4": collab_name,
        },
        ripiego=message,
        approvato=TESTO_APPROVATO_PROMEMORIA,
        finestra_aperta=finestra_aperta,
    )


def avvisi_cliente_accesi() -> bool:
    """Se rifiuto, annullamento e spostamento possono andare su WhatsApp.

    Tutti e quattro i template o niente. A differenza di conferma e promemoria
    qui non c'è ripiego a testo libero: fuori dalla finestra di 24 ore Twilio
    lo accetta e poi non lo consegna, e il salone crederebbe avvisata una
    cliente che non sa niente. Tutti insieme, così le schermate possono dire
    con un sì o un no se il messaggio arriva.
    """
    return _is_configured() and all((
        settings.TWILIO_TEMPLATE_RIFIUTO,
        settings.TWILIO_TEMPLATE_MODIFICA_RIFIUTATA,
        settings.TWILIO_TEMPLATE_ANNULLAMENTO,
        settings.TWILIO_TEMPLATE_SPOSTAMENTO,
    ))


def _data_e_ora(momento) -> tuple[str, str]:
    m = ora_salone(momento)
    return m.strftime("%d/%m/%Y"), m.strftime("%H:%M")


async def send_client_change(
    appointment, tipo: str, *, prima=None, resta=None, finestra_aperta: bool = False
) -> None:
    """Il salone ha rifiutato, annullato o spostato. Da chiamare solo con
    `avvisi_cliente_accesi()`. `prima` e `resta` come nelle email."""
    client = appointment.client
    if tipo == "rifiuto" and resta is not None:
        sid, testo = settings.TWILIO_TEMPLATE_MODIFICA_RIFIUTATA, TESTO_APPROVATO_MODIFICA_RIFIUTATA
        valori = [*_data_e_ora(appointment.start_time), *_data_e_ora(resta.start_time)]
    elif tipo == "rifiuto":
        sid, testo = settings.TWILIO_TEMPLATE_RIFIUTO, TESTO_APPROVATO_RIFIUTO
        valori = [*_data_e_ora(appointment.start_time)]
    elif tipo == "annullamento":
        sid, testo = settings.TWILIO_TEMPLATE_ANNULLAMENTO, TESTO_APPROVATO_ANNULLAMENTO
        valori = [*_data_e_ora(prima or appointment.start_time)]
    elif tipo == "spostamento":
        collab = appointment.collaborator
        sid, testo = settings.TWILIO_TEMPLATE_SPOSTAMENTO, TESTO_APPROVATO_SPOSTAMENTO
        valori = [
            *_data_e_ora(appointment.start_time),
            f"{collab.first_name} {collab.last_name}" if collab else "il collaboratore",
        ]
    else:
        raise ValueError(f"avviso sconosciuto: {tipo}")
    variabili = {str(i): v for i, v in enumerate([client.first_name, *valori], start=1)}
    await send_whatsapp_template(
        client.phone, sid, variabili,
        ripiego=_compila(testo, variabili), approvato=testo, finestra_aperta=finestra_aperta,
    )


# Qui stavano `send_birthday_message` e `send_password_reset_message`.
#
# Tolte il 2026-09-09 quando auguri e reset sono passati a solo email — le
# ragioni stanno per esteso in `notifications.py`, accanto alle funzioni che
# ora mandano solo la posta: gli auguri sono «marketing» per Meta e costano
# molto più di un promemoria, il reset ha un link che Meta vuole come pulsante
# e nasce comunque da una richiesta fatta via email.
#
# Cancellate invece che lasciate lì: una funzione irraggiungibile che sembra
# viva è peggio di una assente, perché il prossimo che legge questo file
# crede che il salone mandi gli auguri su WhatsApp. Se un domani si decide di
# farlo davvero, `git log` le restituisce intatte.


async def send_custom_message_wa(client, body: str) -> None:
    """Messaggio libero dalla pagina Messaggi — testo semplice, niente HTML.

    **Resta testo libero, e questo è il limite da conoscere**: arriva solo a
    chi ha scritto al salone nelle ultime 24 ore. Fuori da quella finestra
    WhatsApp lo rifiuta, e non c'è un template da usare al suo posto — per
    definizione un messaggio scritto a mano non è un testo pre-approvato.

    Non è un difetto da correggere qui: è come funziona WhatsApp. Chi scrive
    a una cliente che non ha scritto per prima deve usare l'email, oppure uno
    dei messaggi automatici, che i template ce l'hanno.
    """
    if not client.phone:
        return
    # Personalizza con il nome se possibile (template con {nome})
    text = body.replace("{nome}", client.first_name)
    await send_whatsapp(client.phone, text)
