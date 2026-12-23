from datetime import datetime, date
from typing import Annotated, Optional
from pydantic import BaseModel, Field, WithJsonSchema, field_validator

from app.utils.phone import to_e164
from app.utils.posta import Email
from app.utils.testo import testo_entro

NOME_MASSIMO = 100


class ClientBase(BaseModel):
    first_name: str
    last_name: str
    phone: Optional[str] = None
    email: Optional[Email] = None
    birth_date: Optional[date] = None
    notes: Optional[str] = None

    @field_validator("first_name")
    @classmethod
    def _nome(cls, value: Optional[str]) -> Optional[str]:
        return testo_entro(NOME_MASSIMO, value)

    @field_validator("last_name")
    @classmethod
    def _cognome(cls, value: Optional[str]) -> Optional[str]:
        # Il salone può non saperlo.
        return testo_entro(NOME_MASSIMO, value, vuoto_ammesso=True)

    @field_validator("phone")
    @classmethod
    def normalise_phone(cls, value: Optional[str]) -> Optional[str]:
        """Store canonically so a hand-entered client and the same client
        registering online resolve to one record. See app/utils/phone.py."""
        return to_e164(value)


class ClientCreate(ClientBase):
    pass


class ClientUpdate(ClientBase):
    first_name: Optional[str] = None
    last_name: Optional[str] = None


class ClientOut(BaseModel):
    """La scheda in lettura. Non eredita da `ClientBase`: rifarebbe i controlli
    di chi scrive, e una sola riga vecchia col telefono storto farebbe rispondere
    500 a tutto l'elenco."""
    model_config = {"from_attributes": True}

    first_name: str
    last_name: str
    phone: Optional[str] = None
    email: Optional[
        Annotated[str, WithJsonSchema({"type": "string", "format": "email"})]
    ] = None
    birth_date: Optional[date] = None
    notes: Optional[str] = None
    id: int
    is_active: bool
    account_id: Optional[int] = None
    created_at: datetime
    # L'email con cui entra nel portale, solo se non è quella della scheda:
    # cambiando quella qui, l'accesso resta sulla vecchia. La riempie la rotta
    # della singola scheda.
    portal_email: Optional[str] = None


class MergeRequest(BaseModel):
    """Quale scheda far confluire in quale.

    La destinazione sta nell'URL, l'origine qui: la scheda che **resta** è
    quella indicata nel percorso, e la scelta la fa chi chiama, non
    un'euristica. Si potrebbe far vincere «la più vecchia» o «quella con più
    appuntamenti» — entrambe ragionevoli, entrambe ogni tanto sbagliate — ma
    la fusione non si annulla, quindi il codice esegue invece di indovinare.
    """
    source_id: int = Field(..., description="La scheda che verrà svuotata e disattivata")


class MergePreview(BaseModel):
    """Cosa comporterebbe la fusione, prima di farla.

    Non è una gentilezza verso l'interfaccia: è l'unico modo che ha chi preme
    il pulsante di sapere che sta spostando dodici appuntamenti e tre incassi
    e non zero. Senza, «unisci» è un pulsante che si preme e si spera.
    """
    source: ClientOut
    target: ClientOut
    moved: dict[str, int]
    filled_fields: list[str]
    notes_merged: bool
    account_moved: bool
    total_rows: int


# Dieci e non dodici come per lo staff: chi lavora in salone ha accesso a
# tutta l'anagrafica e alla cassa, una cliente solo ai propri appuntamenti,
# quindi la soglia segue quello che c'è dietro la porta. Prima non c'era
# nessun minimo lato server — il campo accettava `1` — e un limite scritto
# solo nel form del browser non è un limite: basta chiamare l'API.
MIN_CLIENT_PASSWORD = 10


def _telefono(value: str) -> str:
    """Normalised before registration looks for an existing client by phone,
    so the lookup compares the same shape that admin-entered records hold."""
    normalised = to_e164(value)
    if normalised is None:
        raise ValueError("Il numero di telefono è obbligatorio")
    return normalised


def _nome_scritto_da_lei(value: Optional[str]) -> Optional[str]:
    """Nome e cognome digitati nel portale, da chi non si è ancora dimostrato
    nessuno: finiscono negli avvisi al salone, quindi niente indirizzi web."""
    value = testo_entro(NOME_MASSIMO, value)
    if value and any(c in value for c in "/@"):
        raise ValueError("Scrivi solo il nome")
    return value


def _nascita(value: date) -> date:
    """Catches the two typos a date field invites: the wrong year, and today."""
    today = date.today()
    if value >= today:
        raise ValueError("La data di nascita deve essere nel passato")
    if value < today.replace(year=today.year - 120):
        raise ValueError("Data di nascita non valida")
    return value


class ClientRegister(BaseModel):
    first_name: str
    last_name: str
    phone: str
    email: Email
    password: str = Field(min_length=MIN_CLIENT_PASSWORD)
    # Asked for at sign-up rather than left to be filled in later: the birthday
    # greeting only reaches people whose date is on file, and a field the form
    # never asks about stays empty.
    birth_date: date

    @field_validator("first_name", "last_name")
    @classmethod
    def _nomi(cls, value: str) -> str:
        return _nome_scritto_da_lei(value)

    @field_validator("phone")
    @classmethod
    def normalise_phone(cls, value: str) -> str:
        return _telefono(value)

    @field_validator("birth_date")
    @classmethod
    def must_be_a_plausible_birthday(cls, value: date) -> date:
        return _nascita(value)


class ClientAccountOut(BaseModel):
    model_config = {"from_attributes": True}

    id: int
    email: str
    is_active: bool
    created_at: datetime


class ClientLoginRequest(BaseModel):
    email: Email
    password: str


class VerificationRequired(BaseModel):
    """Registration's answer: an account exists, but it has no session yet."""
    email: Email
    verification_required: bool = True
    # False when the code could not be mailed. The account still exists and a
    # resend can recover it, but the caller must not be told to check an inbox
    # that will stay empty.
    email_sent: bool = True


class DatiRegistrazione(BaseModel):
    """Quello che ha scritto chi sta inserendo il codice, rimandato insieme al
    codice (vedi `verify_email`). Solo la password se arriva dal login: lì il
    resto non è stato riscritto."""
    password: str = Field(min_length=MIN_CLIENT_PASSWORD)
    first_name: Optional[str] = None
    last_name: Optional[str] = None
    phone: Optional[str] = None
    birth_date: Optional[date] = None

    @field_validator("first_name", "last_name")
    @classmethod
    def _nomi(cls, value: Optional[str]) -> Optional[str]:
        return _nome_scritto_da_lei(value)

    @field_validator("phone")
    @classmethod
    def normalise_phone(cls, value: Optional[str]) -> Optional[str]:
        return None if value is None else _telefono(value)

    @field_validator("birth_date")
    @classmethod
    def must_be_a_plausible_birthday(cls, value: Optional[date]) -> Optional[date]:
        return None if value is None else _nascita(value)


class EmailVerification(BaseModel):
    email: Email
    code: str
    # Facoltativo: le app già installate e le pagine già aperte non lo mandano.
    dati: Optional[DatiRegistrazione] = None


class PhoneVerificationRequired(BaseModel):
    """L'esito di `/verify-email` quando il numero non è ancora provato:
    l'indirizzo è confermato, ma la sessione arriva solo dopo anche quello.

    Nessun campo in comune con `TokenResponse` di proposito — è quello che
    permette al frontend di distinguere le due risposte guardando se
    `access_token` c'è, invece di leggere un campo booleano in più che si
    potrebbe dimenticare di controllare.
    """
    phone_verification_required: bool = True
    whatsapp_sent: bool = True
    # Il numero a cui è partito il codice, per scriverlo sullo schermo: chi
    # ha sbagliato una cifra se ne accorge solo vedendolo. Qui si può dire
    # perché chi chiama ha appena dimostrato l'indirizzo; il rinvio
    # (`PhoneResendResult`) invece non lo dice, perché chiederlo basta
    # conoscere un'email.
    phone: Optional[str] = None


class PhoneChange(BaseModel):
    """«Numero sbagliato? Correggilo» dalla schermata del codice WhatsApp.

    La password e non un token: a questo punto la sessione non c'è ancora
    (arriva solo dopo il codice), e chi è sullo schermo l'ha appena scritta —
    per registrarsi o per entrare. È anche ciò che impedisce a chi conosce
    solo l'indirizzo di dirottare i codici su un numero suo.
    """
    email: Email
    password: str
    phone: str

    @field_validator("phone")
    @classmethod
    def normalise_phone(cls, value: str) -> str:
        normalised = to_e164(value)
        if normalised is None:
            raise ValueError("Il numero di telefono è obbligatorio")
        return normalised


class PhoneChangeResult(BaseModel):
    whatsapp_sent: bool
    phone: str


class PhoneVerification(BaseModel):
    email: Email
    code: str


class ResendResult(BaseModel):
    """
    Deliberately the same message whatever the address, so the endpoint cannot
    be used to find out who is registered.

    `email_sent` is the one exception: it goes false only when a send genuinely
    failed, which does reveal that the address was pending. That is a fair
    trade — it only happens while our own mail is broken, and the alternative
    is telling someone to watch an inbox nothing was sent to.
    """
    message: str
    email_sent: bool = True


class PhoneResendResult(BaseModel):
    """Stessa logica di `ResendResult`, un canale dopo."""
    message: str
    whatsapp_sent: bool = True


class PasswordResetRequest(BaseModel):
    email: Email


class PasswordReset(BaseModel):
    token: str
    # Stesso minimo della registrazione: senza, il reset sarebbe la strada
    # per aggirarlo — si registra con una password lunga e la si accorcia
    # subito dopo.
    new_password: str = Field(min_length=MIN_CLIENT_PASSWORD)


class ClientPasswordChange(BaseModel):
    """La cliente cambia la sua dal portale: quella attuale prova che è lei."""
    current_password: str
    new_password: str = Field(min_length=MIN_CLIENT_PASSWORD)


class PortalAccountCreated(BaseModel):
    """L'accesso appena creato dal salone, con la password in chiaro.

    **È l'unico punto di tutto il progetto in cui una password esce da
    un'API**, ed è per questo che ha uno schema suo invece di finire dentro
    `ClientOut`: un campo password su un modello di lettura prima o poi
    comparirebbe in una risposta di elenco. Qui esce una volta, in risposta a
    un `POST` che l'ha appena generata, e non è più recuperabile — a database
    ne resta solo l'hash. Se l'operatore la perde, si rigenera.
    """
    client: ClientOut
    email: str
    temp_password: str


class AdminPasswordReset(BaseModel):
    """Reset fatto dal gestionale: nessun token, ci si fida di `require_admin`.

    Il minimo è quello della cliente e non quello dello staff (12): la password
    che l'admin imposta qui la cliente può cambiarla subito dopo dal portale,
    dove la regola è `MIN_CLIENT_PASSWORD`. Un minimo più alto solo qui
    sembrerebbe una difesa e durerebbe fino al primo cambio.
    """
    new_password: str = Field(min_length=MIN_CLIENT_PASSWORD)
