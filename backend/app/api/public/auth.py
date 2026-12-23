from typing import Annotated, Optional
import logging
from fastapi import Request, APIRouter, BackgroundTasks, Depends, HTTPException, status
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import func, select
from typing import Union
from app.audit import (
    EMAIL_VERIFICATA, LOGIN_BLOCCATO, LOGIN_KO, NUMERO_CORRETTO, REGISTRAZIONE,
    RESET_CHIESTO, RESET_ESEGUITO, TELEFONO_VERIFICATO, TOKEN_RIFIUTATO, VERIFICA_FALLITA,
    evento, login_fallito, login_riuscito,
)
from app.database import get_db
from app.dependencies import get_current_client, sessione_corrente
from app.logging_config import maschera_email, maschera_telefono
from app.rate_limit import limite_accesso, limiter, per_email, per_email_e_ip
from app.models.client import Client, ClientAccount, scheda_eliminata
from app.models.user import User
from app.schemas.client import (
    ClientLoginRequest, ClientPasswordChange, ClientRegister, DatiRegistrazione,
    EmailVerification, PasswordReset, PasswordResetRequest, PhoneChange, PhoneChangeResult, PhoneVerification,
    PhoneVerificationRequired, PhoneResendResult, ResendResult, VerificationRequired,
)
from app.schemas.common import TokenResponse, MessageResponse, RinnovoSessione
from app.services.email_verification import (
    CODE_TTL_MINUTES, VerificationError, check_code, issue_code,
)
from app.services import cambio_password, client_merge, phone_verification, reset_password as reset, sessioni_app
from app.services.chat import collega_conversazione
from app.services.accesso import SCHEDA_ELIMINATA
from app.services.sessioni_sito import token_per, versione_valida
from app.utils.auth import decode_token, hash_password, verifica_a_vuoto, verify_password
from app.utils.nomi import chiave_nome
from app.utils.email import send_verification_code_email
from app.utils.whatsapp import send_verification_code_whatsapp
from app.services.registro import invio

router = APIRouter(prefix="/auth", tags=["Client Auth"])

log = logging.getLogger("nsh.portale")


async def _send_code(db: AsyncSession, account: ClientAccount) -> bool:
    """
    Issue a fresh code and mail it. Returns whether the mail actually left.

    Delivery failure is not fatal — the code is stored, so a later resend can
    recover the account rather than losing it to a transient mail error. But it
    is reported: telling someone a code is on its way when the send failed
    leaves them waiting for an email that will never arrive.
    """
    code = await issue_code(account)
    await db.flush()
    try:
        with invio("codice_verifica"):
            await send_verification_code_email(
                account.email, code, CODE_TTL_MINUTES
            )
        return True
    except Exception:
        # `exception` e non `error`: la causa vera sta nello stack (SMTP che
        # rifiuta, quota Brevo finita, DNS), e senza quello resta solo «non è
        # partita», che non dice cosa fare.
        log.exception(
            "invio del codice di verifica fallito",
            extra={"id_account": account.id},
        )
        return False


async def _send_phone_code(db: AsyncSession, account: ClientAccount) -> tuple[bool, Optional[str]]:
    """Stessa cosa di `_send_code`, un canale dopo: emette un codice fresco e
    lo manda su WhatsApp. Risponde se è partito e **a quale numero**, perché
    la schermata del codice lo scrive: chi ha sbagliato una cifra se ne
    accorge solo vedendolo.

    Il numero è quello corretto dalla schermata stessa (`phone_pending`) se
    c'è, altrimenti quello della scheda collegata — che dopo la verifica
    dell'email può essere la scheda del salone, col numero che aveva il
    salone e non quello scritto alla registrazione.

    Nessun numero (nessuna scheda collegata, o una scheda senza telefono)
    non dovrebbe succedere per la via normale — la registrazione ne crea una
    insieme all'account — ma resta possibile su una riga più vecchia della
    funzionalità stessa, quindi si risponde `False` invece di sollevare.
    """
    numero = await phone_verification.numero_in_verifica(db, account)
    if not numero:
        return False, None

    code = await phone_verification.issue_code(account)
    await db.flush()
    try:
        with invio("codice_verifica"):
            await send_verification_code_whatsapp(numero, code)
        return True, numero
    except Exception:
        log.exception(
            "invio del codice di verifica telefono fallito",
            extra={"id_account": account.id},
        )
        return False, numero


@router.post("/register", response_model=VerificationRequired, status_code=status.HTTP_201_CREATED)
# Due tetti, come su tutte le rotte della registrazione (vedi `rate_limit`):
# stretto per indirizzo, largo per IP. Era solo «5 all'ora per IP», e il Wi-Fi
# del salone è un IP solo per tutte le clienti.
@limiter.limit("5/hour", key_func=per_email)
@limiter.limit("20/hour")
async def register(
    request: Request, payload: ClientRegister, db: Annotated[AsyncSession, Depends(get_db)]
):
    existing = (await db.execute(
        select(ClientAccount).where(ClientAccount.email == payload.email)
    )).scalar_one_or_none()

    # Staff and clients share one sign-in screen, so an address can only mean
    # one account. Salon staff who also want to book do so with another address.
    # Stesso messaggio per tutte e due: dire «è dello staff» darebbe a chiunque
    # l'elenco degli indirizzi con cui si entra nel gestionale.
    staff = (await db.execute(
        select(User.id).where(User.email == payload.email)
    )).scalar_one_or_none()
    if staff is not None or (existing and existing.email_verified):
        raise HTTPException(status_code=400, detail=(
            "Email già registrata. Accedi con la tua password o usa un altro "
            "indirizzo; se non riesci a entrare contatta il salone."
        ))

    if existing:
        # An unverified account proves nothing about who owns the address, so it
        # must not be able to hold it hostage: whoever registers next takes it
        # over and gets the new code. Only the mailbox owner can finish.
        #
        # Nome, numero e data di nascita di questo secondo tentativo **non** si
        # scrivono qui: chiunque conosca l'indirizzo potrebbe mettere il
        # proprio cellulare sulla scheda di un'altra, e ricevere il codice
        # WhatsApp che apre l'account. Valgono quelli che arrivano insieme al
        # codice email (`_applica_dati`), password compresa.
        existing.password_hash = await hash_password(payload.password)
        sent = await _send_code(db, existing)
        # Registrarsi di nuovo su un indirizzo non verificato **riscrive la
        # password** di quell'account. È voluto (vedi sopra), ma è anche il
        # punto in cui qualcuno prova a prendersi l'indirizzo di un altro, e
        # sapere quante volte è successo su un indirizzo solo è utile.
        evento(
            REGISTRAZIONE, id_account=existing.id,
            email=maschera_email(existing.email), tipo="ripresa_non_verificata",
        )
        return VerificationRequired(email=existing.email, email_sent=sent)

    account = ClientAccount(
        email=payload.email,
        password_hash=await hash_password(payload.password),
        email_verified=False,
    )
    db.add(account)
    await db.flush()

    # No record the salon already holds is touched here, and that is the whole
    # point. Attaching an account to an existing client is a claim about who
    # someone is, and at this moment nothing has been proven: the address has
    # not been confirmed yet and the phone number was never checked at all.
    #
    # This used to match `phone OR email` and overwrite `account_id` on the
    # spot. Knowing a client's mobile number — which in a neighbourhood salon
    # is the least secret thing there is — was therefore enough to be handed
    # her appointment history, and enough to detach her from her own record
    # without even reading the confirmation email.
    #
    # So sign-up only ever creates its own row. Folding it into the salon's
    # record happens in verify-email, once the address has been proven, and
    # in verify-phone — by number and name — once the number has.
    db.add(Client(
        first_name=payload.first_name,
        last_name=payload.last_name,
        phone=payload.phone,
        email=payload.email,
        birth_date=payload.birth_date,
        account_id=account.id,
    ))

    sent = await _send_code(db, account)
    evento(
        REGISTRAZIONE, id_account=account.id,
        email=maschera_email(account.email), tipo="nuovo",
    )
    return VerificationRequired(email=account.email, email_sent=sent)


async def _applica_dati(
    db: AsyncSession, account: ClientAccount, dati: DatiRegistrazione
) -> None:
    """Vale quello che ha scritto chi ha il codice, non l'ultimo che si è
    registrato con questo indirizzo.

    Registrarsi di nuovo su un indirizzo non ancora confermato riscrive la
    password, ed è voluto. Ma fra la registrazione e il codice poteva farlo un
    estraneo che conosce solo l'email: la cliente inseriva il *suo* codice e
    confermava un account con la password dell'altro. Il codice arriva solo
    nella casella, quindi chi lo presenta è l'unico a poter dire password,
    nome e numero — anche se ha corretto un errore rifacendo la registrazione.
    """
    if not await verify_password(dati.password, account.password_hash):
        account.password_hash = await hash_password(dati.password)
        # Una registrazione rifatta con un'altra password, o qualcuno che ci
        # ha provato: da qui in poi non conta più, ma resta scritto.
        evento(
            REGISTRAZIONE, logging.WARNING, id_account=account.id,
            email=maschera_email(account.email), tipo="password_di_un_altro_tentativo",
        )

    scheda = (await db.execute(
        select(Client).where(Client.account_id == account.id)
    )).scalar_one_or_none()
    if scheda is None:
        return
    for campo in ("first_name", "last_name", "phone", "birth_date"):
        valore = getattr(dati, campo)
        if isinstance(valore, str):
            valore = valore.strip()
        if valore:
            setattr(scheda, campo, valore)


async def _adopt_salon_record(db: AsyncSession, account: ClientAccount) -> None:
    """Fold the sign-up row into the salon's own record, if they are the same person.

    Runs only after the code has been entered, so the address is the one fact
    about this person that has actually been established — which is why it is
    the only thing matched on. A phone number is not proof *yet*: anyone can
    type someone else's, and doing so is what used to hand over a stranger's
    history. It becomes proof one step later, with the WhatsApp code — which
    is where `_collega_per_telefono` matches on it.

    Solo schede attive: una eliminata, o già unita a un'altra, non la vede più
    nessuno, e l'account ci finirebbe dentro senza poter prenotare.

    Only an unclaimed record is adopted. Two people can legitimately share a
    number or an old address — a couple, a mother and daughter — and whoever
    registers second must not inherit the first one's appointments.

    Addresses are stored in lower case (`utils/posta.py`), so a record the
    salon typed as `Mario.Rossi@…` matches a sign-up as `mario.rossi@…`: it is
    the same mailbox, and the code has just proven who reads it.
    """
    from app.models.appointment import Appointment

    stub = (await db.execute(
        select(Client).where(Client.account_id == account.id)
    )).scalar_one_or_none()
    if stub is None:
        return

    salon_record = (await db.execute(
        select(Client)
        .where(
            Client.email == account.email,
            Client.account_id.is_(None),
            Client.is_active == True,  # noqa: E712 — confronto SQL
        )
        .order_by(Client.id)
        .limit(1)
    )).scalar_one_or_none()
    if salon_record is None:
        return

    # The salon's row is the one that survives: it carries the appointment
    # history, the notes and whatever else was recorded in person.
    salon_record.account_id = account.id
    if not salon_record.phone:
        salon_record.phone = stub.phone
    if not salon_record.birth_date:
        salon_record.birth_date = stub.birth_date

    stub.account_id = None
    await db.flush()

    # Il momento in cui un account prende possesso di una scheda che il salone
    # aveva già — cioè dello storico appuntamenti e delle note di quella
    # persona. È il singolo passaggio di questo codice in cui dei dati
    # cambiano proprietario, quindi è quello che deve restare scritto: se un
    # giorno qualcuno finisce collegato alla scheda sbagliata, questa riga
    # dice quando e a partire da quale account.
    log.info(
        "scheda del salone collegata all'account",
        extra={
            "id_account": account.id,
            "id_scheda": salon_record.id,
            "id_scheda_registrazione": stub.id,
        },
    )

    # Normally the sign-up row is minutes old and empty, so it just goes. But
    # someone can register, ignore the email for a week, and verify later — and
    # in the meantime the salon may have booked against that row, having seen it
    # in the client list. Then deleting it would take a real appointment with
    # it, and two rows the salon can merge deliberately beats one that silently
    # lost something.
    booked = (await db.execute(
        select(func.count()).select_from(Appointment).where(Appointment.client_id == stub.id)
    )).scalar_one()
    if booked == 0:
        await db.delete(stub)


async def _collega_per_telefono(db: AsyncSession, account: ClientAccount) -> None:
    """Riunisce alla scheda dell'account quelle con lo stesso numero e nome.

    Le schede senza account nascono in due modi: il salone che segna una
    cliente con nome, cognome e telefono, e chi prenota dal portale senza
    registrarsi. Nessuna delle due ha un'email, quindi `_adopt_salon_record`
    non le trova mai: senza questo passo chi si registra dopo non vedrebbe i
    propri appuntamenti, e il salone si ritroverebbe con due schede.

    Gira solo qui, a codice WhatsApp appena confermato: è il momento in cui
    il numero smette di essere una cosa digitata e diventa una cosa
    dimostrata. Prima, bastava conoscere il cellulare di qualcuno per
    prendersi il suo storico — il difetto che la nota in `register` racconta.

    Il numero da solo non basta comunque: madre e figlia col fisso di casa
    hanno due schede e lo stesso numero. Serve anche il nome, confrontato
    ignorando maiuscole, accenti e spazi (`app/utils/nomi.py`). «Maria» e
    «Maria Rosaria» restano due schede, da unire a mano se sono la stessa
    persona.

    Solo schede senza account: una scheda che ne ha già uno è di chi entra
    con quella password, e toglierla sarebbe chiudere fuori qualcuno.

    L'unione è quella di «Unisci» (`client_merge`): sopravvive la scheda più
    vecchia, che porta lo storico e le note del salone, e l'account ci si
    sposta sopra; le altre restano disattivate con scritto dove sono finite.
    """
    propria = (await db.execute(
        select(Client).where(Client.account_id == account.id)
    )).scalar_one_or_none()
    if propria is None or not propria.phone:
        return

    chiave = chiave_nome(propria.first_name, propria.last_name)
    stesso_numero = (await db.execute(
        select(Client).where(
            Client.phone == propria.phone,
            Client.account_id.is_(None),
            Client.is_active == True,  # noqa: E712 — confronto SQL
            Client.id != propria.id,
        )
    )).scalars().all()
    sue = [c for c in stesso_numero if chiave_nome(c.first_name, c.last_name) == chiave]
    if not sue:
        return

    tutte = [propria, *sue]
    # Fra le attive: la propria può essere stata eliminata dal salone mentre la
    # registrazione era a metà, e unirci dentro quella buona la nasconderebbe.
    superstite = min((c for c in tutte if c.is_active), key=lambda c: c.id)
    for altra in tutte:
        if altra.id != superstite.id:
            await client_merge.esegui(db, superstite.id, altra.id, origine_eliminata=True)

    # Come per l'email: è il passaggio in cui uno storico cambia
    # proprietario, quindi resta scritto chi, quando e da quali schede.
    log.info(
        "schede collegate all'account per telefono e nome",
        extra={
            "id_account": account.id,
            "id_scheda": superstite.id,
            "id_schede_unite": [c.id for c in tutte if c.id != superstite.id],
        },
    )


@router.post("/verify-email", response_model=Union[TokenResponse, PhoneVerificationRequired])
@limiter.limit("10/minute", key_func=per_email)
@limiter.limit("30/minute")
async def verify_email(
    request: Request, payload: EmailVerification, db: Annotated[AsyncSession, Depends(get_db)]
):
    """Exchange the emailed code for the next step.

    Non è più «per la sessione»: da quando il numero va provato pure lui, la
    sessione parte solo dopo *entrambi* i codici. Un account che aveva già
    `phone_verified=True` — grandfathered da chi si è registrato prima che
    questo passo esistesse, o chi lo ha già completato — la prende comunque
    qui, senza aspettare un secondo codice che non serve.
    """
    # Bloccata: con le richieste mandate tutte insieme ognuna leggerebbe lo
    # stesso contatore, e cento tentativi costerebbero come uno.
    account = (await db.execute(
        select(ClientAccount).where(ClientAccount.email == payload.email).with_for_update()
    )).scalar_one_or_none()
    if not account:
        evento(
            VERIFICA_FALLITA, logging.WARNING,
            email=maschera_email(payload.email), motivo="indirizzo_sconosciuto",
        )
        raise HTTPException(status_code=400, detail="Codice o indirizzo non validi")

    try:
        await check_code(account, payload.code)
    except VerificationError as e:
        # Committed, not flushed: get_db rolls back on any exception, so a
        # flush here would be undone by the raise below and every wrong guess
        # would be free. The attempt budget only exists if this survives.
        await db.commit()
        # Il codice tentato non entra nel log — né qui né altrove: è una
        # credenziale, e finirebbe accanto all'indirizzo a cui appartiene.
        evento(
            VERIFICA_FALLITA, logging.WARNING,
            id_account=account.id, email=maschera_email(account.email),
            motivo="codice_non_valido",
        )
        raise HTTPException(status_code=400, detail=e.detail)

    if payload.dati is not None:
        await _applica_dati(db, account, payload.dati)

    # The address is proven from here on, which is the only moment at which it
    # is safe to attach this account to a record the salon already had.
    await _adopt_salon_record(db, account)

    await db.flush()
    evento(
        EMAIL_VERIFICATA, id_account=account.id,
        email=maschera_email(account.email),
    )

    if account.phone_verified:
        return token_per(account)

    sent, numero = await _send_phone_code(db, account)
    return PhoneVerificationRequired(whatsapp_sent=sent, phone=numero)


@router.post("/verify-phone", response_model=TokenResponse)
@limiter.limit("10/minute", key_func=per_email)
@limiter.limit("30/minute")
async def verify_phone(
    request: Request, payload: PhoneVerification, db: Annotated[AsyncSession, Depends(get_db)]
):
    """Exchange the WhatsApp code for a session. This is where the account starts.

    Trovato per email e non per numero: a questo punto il numero non è ancora
    dimostrato, quindi non è un identificativo affidabile — è esattamente il
    problema che questa funzionalità chiude, e usarlo per cercare l'account
    lo riaprirebbe.
    """
    # Bloccata: con le richieste mandate tutte insieme ognuna leggerebbe lo
    # stesso contatore, e cento tentativi costerebbero come uno.
    account = (await db.execute(
        select(ClientAccount).where(ClientAccount.email == payload.email).with_for_update()
    )).scalar_one_or_none()
    if not account:
        evento(
            VERIFICA_FALLITA, logging.WARNING,
            email=maschera_email(payload.email), motivo="indirizzo_sconosciuto",
        )
        raise HTTPException(status_code=400, detail="Codice o indirizzo non validi")

    if not account.email_verified:
        # Il telefono non si verifica prima dell'indirizzo: l'ordine dei due
        # passi non è arbitrario, vedi il modo in cui il frontend li mostra.
        raise HTTPException(status_code=400, detail="Verifica prima il tuo indirizzo email")

    try:
        await phone_verification.check_code(account, payload.code)
    except phone_verification.VerificationError as e:
        await db.commit()
        evento(
            VERIFICA_FALLITA, logging.WARNING,
            id_account=account.id, email=maschera_email(account.email),
            motivo="codice_telefono_non_valido",
        )
        raise HTTPException(status_code=400, detail=e.detail)

    # Il numero corretto dalla schermata del codice è dimostrato adesso, e
    # solo adesso passa sulla scheda. Prima del collegamento qui sotto,
    # perché quello cerca per numero, e deve cercare quello appena provato.
    if account.phone_pending:
        propria = (await db.execute(
            select(Client).where(Client.account_id == account.id)
        )).scalar_one_or_none()
        if propria is not None:
            propria.phone = account.phone_pending
        account.phone_pending = None
        await db.flush()

    # Il numero è dimostrato da qui in poi: è il momento in cui si può
    # cercare, per numero, quello che il salone aveva già di questa persona.
    await _collega_per_telefono(db, account)
    # E la chat di quel numero, se aveva già scritto, prende il suo nome.
    scheda = (await db.execute(
        select(Client).where(Client.account_id == account.id)
    )).scalar_one_or_none()
    if scheda is not None:
        await collega_conversazione(db, scheda)

    await db.flush()
    evento(
        TELEFONO_VERIFICATO, id_account=account.id,
        email=maschera_email(account.email),
    )
    return token_per(account)


@router.post("/refresh", response_model=TokenResponse)
@limiter.limit("30/minute")
async def refresh(
    request: Request, payload: RinnovoSessione, db: Annotated[AsyncSession, Depends(get_db)],
):
    """Rinnova la sessione di una cliente, prima che scada.

    Mancava, e il portale quindi buttava via il refresh token che il login
    gli dava: dopo 30 minuti la cliente risultava ancora collegata ma ogni
    richiesta tornava «Token non valido», anche «Invia richiesta». Fra l'11 e
    il 13/10 sette prenotazioni rifiutate così, da due clienti che non sono
    più riuscite a prenotare online.

    Accetta solo refresh token *cliente* — lo scambio dello staff rifiuta
    quelli cliente, questo rifiuta quelli staff, per lo stesso motivo — e
    rilascia solo se varrebbero ancora le condizioni del login: account
    attivo, email e telefono verificati, scheda non eliminata. Disattivare un
    account toglie il rinnovo, non solo il prossimo login; e così cambiare la
    password (`versione_valida`).
    """
    data = decode_token(payload.refresh_token)
    if not data or not data.get("refresh") or data.get("sub") is None:
        evento(TOKEN_RIFIUTATO, motivo="refresh_non_valido", punto="rinnovo_portale")
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Sessione scaduta")
    if data.get("type") != "client":
        evento(
            TOKEN_RIFIUTATO, logging.WARNING,
            motivo="refresh_staff_su_rinnovo_portale", punto="rinnovo_portale",
        )
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Sessione scaduta")

    account = (await db.execute(
        select(ClientAccount).where(ClientAccount.id == int(data["sub"]))
    )).scalar_one_or_none()
    if (
        account is None or not account.is_active
        or not account.email_verified or not account.phone_verified
        or not versione_valida(data, account) or await scheda_eliminata(db, account)
    ):
        evento(TOKEN_RIFIUTATO, motivo="account_non_utilizzabile", punto="rinnovo_portale")
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Sessione scaduta")

    return token_per(account)


@router.post("/resend-code", response_model=ResendResult)
@limiter.limit("3/hour", key_func=per_email_e_ip)
@limiter.limit("10/hour", key_func=per_email)
@limiter.limit("20/hour")
async def resend_code(
    request: Request, payload: PasswordResetRequest, db: Annotated[AsyncSession, Depends(get_db)]
):
    """Issue a new code, replacing any outstanding one."""
    account = (await db.execute(
        select(ClientAccount).where(ClientAccount.email == payload.email)
    )).scalar_one_or_none()

    sent = True
    if account and not account.email_verified:
        sent = await _send_code(db, account)

    # The message is the same for every address; only a genuine send failure
    # changes the answer. See ResendResult for why that trade is worth making.
    return ResendResult(
        message="Se l'indirizzo è in attesa di verifica, riceverai un nuovo codice",
        email_sent=sent,
    )


@router.post("/resend-phone-code", response_model=PhoneResendResult)
# Il tetto per IP è più basso che per l'email: ogni invio è un WhatsApp, che
# costa e che, mandato a raffica, rovina la reputazione del numero del salone.
@limiter.limit("3/hour", key_func=per_email)
@limiter.limit("10/hour")
async def resend_phone_code(
    request: Request, payload: PasswordResetRequest, db: Annotated[AsyncSession, Depends(get_db)]
):
    """Stessa cosa di `resend-code`, un canale dopo."""
    account = (await db.execute(
        select(ClientAccount).where(ClientAccount.email == payload.email)
    )).scalar_one_or_none()

    sent = True
    if account and account.email_verified and not account.phone_verified:
        # Il numero non torna indietro: per chiedere un rinvio basta
        # conoscere un indirizzo, e la risposta direbbe il cellulare di chi.
        sent, _ = await _send_phone_code(db, account)

    return PhoneResendResult(
        message="Se il numero è in attesa di verifica, riceverai un nuovo codice",
        whatsapp_sent=sent,
    )


@router.post("/change-phone", response_model=PhoneChangeResult)
# Come il rinvio, ogni chiamata è un WhatsApp. In più qui si controlla una
# password: i tetti stretti sono anche ciò che impedisce di usare questa
# rotta per provarne a raffica al posto del login.
@limiter.limit("3/hour", key_func=per_email)
@limiter.limit("10/hour")
async def change_phone(
    request: Request, payload: PhoneChange, db: Annotated[AsyncSession, Depends(get_db)]
):
    """«Numero sbagliato? Correggilo», dalla schermata del codice WhatsApp.

    Nasce da un caso vero, il 2 ottobre: una cliente scrive male il proprio
    numero, il codice arriva a un estraneo — che lo legge — e lei, che non lo
    vede arrivare, non ha altra strada che registrarsi da capo con un'altra
    email, lasciando dietro di sé un account a metà.

    Il numero nuovo non va sulla scheda: aspetta in `phone_pending` finché
    il codice non torna (vedi `verify_phone`), perché la scheda può essere
    quella del salone e un numero mai provato non deve sostituire quello
    che il salone aveva.

    Solo prima della conferma del numero. Cambiare un numero già dimostrato
    è un'altra cosa — vorrebbe dire spostare conferme e promemoria su un
    telefono nuovo con la sola password — e la fa il salone, dalla scheda.
    """
    account = (await db.execute(
        select(ClientAccount).where(ClientAccount.email == payload.email)
    )).scalar_one_or_none()
    if not account or not await verify_password(payload.password, account.password_hash):
        # Un controllo di password come quello del login, quindi scritto
        # come un login fallito — con `via` per sapere da dove è arrivato.
        evento(
            LOGIN_KO, logging.WARNING, email=maschera_email(payload.email),
            motivo="password_errata" if account else "account_inesistente",
            via="cambio_numero",
        )
        raise HTTPException(status_code=401, detail="Credenziali non valide")
    if not account.is_active:
        raise HTTPException(status_code=403, detail="Account disabilitato")
    if not account.email_verified:
        raise HTTPException(status_code=400, detail="Verifica prima il tuo indirizzo email")
    if account.phone_verified:
        raise HTTPException(
            status_code=409,
            detail="Il tuo numero è già confermato. Per cambiarlo contatta il salone.",
        )
    scheda = (await db.execute(
        select(Client.id).where(Client.account_id == account.id)
    )).scalar_one_or_none()
    if scheda is None:
        # Senza scheda il numero non avrebbe dove andare, nemmeno dopo il codice.
        raise HTTPException(
            status_code=409, detail="Non troviamo la tua scheda. Contatta il salone.",
        )

    prima = await phone_verification.numero_in_verifica(db, account)
    account.phone_pending = payload.phone
    sent, numero = await _send_phone_code(db, account)
    evento(
        NUMERO_CORRETTO, id_account=account.id, email=maschera_email(account.email),
        prima=maschera_telefono(prima), dopo=maschera_telefono(payload.phone),
    )
    return PhoneChangeResult(whatsapp_sent=sent, phone=numero or payload.phone)


@router.post("/login", response_model=TokenResponse)
@limite_accesso
async def login(
    request: Request, payload: ClientLoginRequest, db: Annotated[AsyncSession, Depends(get_db)]
):
    result = await db.execute(select(ClientAccount).where(ClientAccount.email == payload.email))
    account = result.scalar_one_or_none()
    if account is None:
        await verifica_a_vuoto(payload.password)
    if not account or not await verify_password(payload.password, account.password_hash):
        login_fallito(
            email=payload.email,
            motivo="password_errata" if account else "account_inesistente",
        )
        raise HTTPException(status_code=401, detail="Credenziali non valide")
    if not account.is_active:
        evento(
            LOGIN_BLOCCATO, logging.INFO, tipo="client", id_account=account.id,
            email=maschera_email(account.email), motivo="account_disattivato",
        )
        raise HTTPException(status_code=403, detail="Account disabilitato")
    if not account.email_verified:
        # Distinct from bad credentials on purpose: the password was right, and
        # the caller needs to be sent to the code screen rather than told to
        # try again. Only reachable by someone who already knows the password.
        evento(
            LOGIN_BLOCCATO, logging.INFO, tipo="client", id_account=account.id,
            email=maschera_email(account.email), motivo="email_non_verificata",
        )
        raise HTTPException(
            status_code=403,
            detail="Indirizzo email non ancora verificato. Inserisci il codice che ti abbiamo inviato.",
        )
    if not account.phone_verified:
        # Stessa logica del controllo sopra, un canale dopo: la password è
        # giusta, manca solo l'ultimo passo dell'onboarding.
        evento(
            LOGIN_BLOCCATO, logging.INFO, tipo="client", id_account=account.id,
            email=maschera_email(account.email), motivo="telefono_non_verificato",
        )
        # Una risposta e non un'eccezione, per avere un campo accanto a
        # `detail`: il numero da scrivere sulla schermata del codice. Si può
        # dire perché la password è giusta, cioè chi chiama è chi l'ha messo.
        return JSONResponse(status_code=403, content={
            "detail": "Numero di telefono non ancora verificato. Inserisci il codice che ti abbiamo inviato su WhatsApp.",
            "phone": await phone_verification.numero_in_verifica(db, account),
        })

    if await scheda_eliminata(db, account):
        evento(
            LOGIN_BLOCCATO, tipo="client", id_account=account.id,
            email=maschera_email(account.email), motivo="scheda_eliminata",
        )
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=SCHEDA_ELIMINATA)

    login_riuscito(tipo="client", id_account=account.id, email=account.email)
    return token_per(account)


# La pagina del portale che riceve il link della mail.
PERCORSO_RESET = "/booking/reset-password"


async def _manda_reset(
    id_account: int, email: str, nome: str, reset_url: str, id_scheda: Optional[int],
) -> None:
    from app.utils.notifications import notify_password_reset

    try:
        await notify_password_reset(email, nome, reset_url, client_id=id_scheda)
    except Exception:
        log.exception(
            "invio delle istruzioni di reset fallito", extra={"id_account": id_account},
        )


@router.post("/forgot-password", response_model=MessageResponse)
@limiter.limit("3/hour", key_func=per_email_e_ip)
@limiter.limit("10/hour", key_func=per_email)
@limiter.limit("10/hour")
async def forgot_password(
    request: Request, payload: PasswordResetRequest, dopo: BackgroundTasks,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    from app.config import settings

    result = await db.execute(select(ClientAccount).where(ClientAccount.email == payload.email))
    account = result.scalar_one_or_none()
    if account:
        # Il token va dopo `#`, non dopo `?`: la parte dopo `#` il browser non
        # la manda al server, quindi non finisce nel registro di nginx a ogni
        # apertura del link. La pagina la legge e la toglie subito
        # dall'indirizzo (`ResetPasswordPage`). Il percorso deve esistere fra
        # le rotte del frontend: fino al 2026-11-11 non c'era, e il link
        # riportava alla home — `test_reset_password_portale.py` lo controlla.
        reset_url = f"{settings.FRONTEND_URL.rstrip('/')}{PERCORSO_RESET}#token={reset.crea(account)}"
        scheda = (await db.execute(
            select(Client).where(Client.account_id == account.id)
        )).scalar_one_or_none()
        # Dopo la risposta: spedirla prima la farebbe tardare solo per gli
        # indirizzi registrati, e il tempo direbbe quello che il testo tace.
        dopo.add_task(
            _manda_reset, account.id, account.email, scheda.first_name if scheda else "",
            reset_url, scheda.id if scheda else None,
        )
        # Solo se l'account esiste: la risposta è volutamente identica nei due
        # casi, e un evento scritto anche per gli indirizzi sconosciuti
        # riempirebbe il registro di righe su indirizzi che non ci riguardano.
        evento(RESET_CHIESTO, id_account=account.id, email=maschera_email(account.email))
    return MessageResponse(message="Se l'email è registrata, riceverai le istruzioni per il reset")


@router.post("/reset-password", response_model=MessageResponse)
@limiter.limit("10/minute")
async def reset_password(
    request: Request, payload: PasswordReset, db: Annotated[AsyncSession, Depends(get_db)]
):
    try:
        account = await reset.account_di(db, payload.token)
    except reset.TokenScaduto as e:
        evento(
            RESET_ESEGUITO, logging.WARNING,
            id_account=e.id_account, esito="token_scaduto",
        )
        raise HTTPException(status_code=400, detail="Token scaduto")
    if account is None:
        evento(RESET_ESEGUITO, logging.WARNING, esito="token_non_valido")
        raise HTTPException(status_code=400, detail="Token non valido")

    account.password_hash = await hash_password(payload.new_password)
    await sessioni_app.chiudi_tutte(db, account, "password_cambiata")
    await db.commit()  # prima di rispondere: i telefoni devono essere già fuori
    # Un cambio password riuscito è il singolo evento che più spesso segna il
    # passaggio di un account da una persona a un'altra. Se una cliente dice
    # «non entro più», questa riga dice quando la password è stata cambiata e
    # da quale indirizzo IP è arrivata la richiesta.
    evento(
        RESET_ESEGUITO, id_account=account.id,
        email=maschera_email(account.email), esito="ok",
    )
    return MessageResponse(message="Password aggiornata con successo")


@router.post("/change-password", response_model=Optional[TokenResponse])
@limiter.limit("10/minute;30/hour")
async def change_password(
    request: Request,
    payload: ClientPasswordChange,
    db: Annotated[AsyncSession, Depends(get_db)],
    account: Annotated[ClientAccount, Depends(get_current_client)],
):
    """La cliente cambia la sua password, per esempio quella ricevuta al banco."""
    esito = await cambio_password.cambia(
        db, account, payload.current_password, payload.new_password,
        questa=sessione_corrente.get(),
    )
    evento(
        RESET_ESEGUITO, id_account=account.id, email=maschera_email(account.email),
        esito="ok", via="area_personale",
    )
    return esito
