from datetime import datetime
from typing import Literal, Optional, List
from pydantic import BaseModel, Field, field_validator
from app.models.appointment import AppointmentStatus, AppointmentOrigin
from app.models.payment import PaymentMethod, PaymentType, incassi_validi
from app.schemas.product import ProdottoVenduto


def coperto_da_buoni(a) -> float:
    """Quanto della visita è pagato con buoni regalo; gli storni sono negativi."""
    return round(sum(float(r.amount) for r in a.gift_card_redemptions), 2)


class AppointmentServiceOut(BaseModel):
    model_config = {"from_attributes": True}

    id: int
    service_id: int
    price_snapshot: float


class AppointmentBase(BaseModel):
    client_id: int
    collaborator_id: int
    start_time: datetime
    end_time: datetime
    notes: Optional[str] = None


class AppointmentCreate(AppointmentBase):
    service_ids: List[int]
    origin: AppointmentOrigin = AppointmentOrigin.salon


class AppointmentUpdate(BaseModel):
    collaborator_id: Optional[int] = None
    start_time: Optional[datetime] = None
    end_time: Optional[datetime] = None
    notes: Optional[str] = None
    visit_notes: Optional[str] = None
    service_ids: Optional[List[int]] = None


class AppointmentComplete(BaseModel):
    """Corpo facoltativo di `POST /appointments/{id}/complete`.

    La nota di visita si scrive qui perché è qui che si sa cosa scrivere: il
    colore usato, la reazione del capello, cosa rifare la volta dopo. Il campo
    esisteva da sempre nel modello e nessuna schermata lo riempiva, quindi il
    salone segnava tutto in `Client.notes` — dove la nota di oggi cancella
    quella di tre mesi fa.
    """

    visit_notes: Optional[str] = None


class AppointmentCheckout(BaseModel):
    """Corpo di `POST /appointments/{id}/checkout`: chiudere la visita e incassarla.

    Contanti o carta, come ha chiesto il salone. Il misto esiste nella Cassa
    per i casi rari; qui resta fuori per tenere l'incasso a un tocco.
    """
    method: Literal["contanti", "carta"]
    # Precompilato col totale dei servizi, ma modificabile: sconto, un
    # prodotto aggiunto, un servizio cambiato all'ultimo. Zero solo se un buono
    # regalo copre già tutto: lo controlla la rotta.
    amount: float = Field(le=10000)
    visit_notes: Optional[str] = None
    # Venduti alla fine della visita (richiesta del 2026-10-08): incassati
    # con lo stesso metodo, in un pagamento di tipo «prodotto» separato da
    # quello dei servizi, e scalati dal magazzino.
    products: List[ProdottoVenduto] = Field(default_factory=list, max_length=30)

    # Non `Field(ge=0)`: il contratto dell'app aveva `gt=0`, e il confronto
    # prende il cambio di parola per una restrizione.
    @field_validator("amount")
    @classmethod
    def _non_negativo(cls, v: float) -> float:
        if not v >= 0:
            raise ValueError("L'importo non può essere negativo")
        return v


class AppointmentReject(BaseModel):
    reason: Optional[str] = None


class AppointmentReschedule(BaseModel):
    alternative_time: datetime


class AppointmentOut(BaseModel):
    model_config = {"from_attributes": True}

    id: int
    client_id: int
    collaborator_id: int
    start_time: datetime
    end_time: datetime
    status: AppointmentStatus
    origin: AppointmentOrigin
    notes: Optional[str] = None
    visit_notes: Optional[str] = None
    rejection_reason: Optional[str] = None
    alternative_time: Optional[datetime] = None
    reminder_sent: bool
    created_at: datetime
    appointment_services: List[AppointmentServiceOut] = []


class AppointmentOutWithNames(AppointmentOut):
    """An appointment with the names and the total the caller would otherwise
    have to fetch one by one.

    Every field below defaults to empty, so an endpoint that builds this by
    hand and forgets one answers with a plausible-looking blank instead of
    failing — which is exactly how `service_names` went out empty from every
    route for as long as it existed. Build it with `from_appointment` and the
    rule stays in one place.
    """

    client_name: str = ""
    # Il telefono della cliente: senza internet in salone (2026-11-27) è
    # l'unico modo di avvisarla, e l'agenda salvata per l'offline lo porta.
    client_phone: Optional[str] = None
    # Se rifiuto, annullamento e spostamento le arrivano per email, o se va
    # chiamata. Solo sì o no: l'indirizzo qui non serve a nessuno.
    client_has_email: bool = False
    # Lo stesso per WhatsApp: ha il numero, e il salone può mandarglieli lì.
    client_gets_whatsapp: bool = False
    # L'ultimo avviso alla cliente, se non le è arrivato da nessuna parte:
    # «conferma», «spostamento»… (`registro.TIPI`). Va chiamata.
    avviso_non_arrivato: Optional[str] = None
    collaborator_name: str = ""
    service_names: List[str] = []
    # Allineati a `service_names`, `None` per un servizio senza colore: il
    # calendario colora il blocco col primo.
    service_colors: List[Optional[str]] = []
    total_price: float = 0.0
    # Quanto è stato incassato per i servizi di questo appuntamento, e come;
    # `None` se non ancora. `misto` anche quando sono due incassi diversi.
    paid_amount: Optional[float] = None
    paid_method: Optional[str] = None
    # Quanto è stato scalato da buoni regalo per questa visita.
    gift_card_amount: float = 0.0
    # Quanto resta da incassare per i servizi, tolti i buoni; 0 se saldata.
    amount_due: float = 0.0
    # Saldata: incassata, o coperta per intero da un buono.
    settled: bool = False
    # I prodotti venduti a questa visita: totale incassato, `None` se nessuno.
    products_paid_amount: Optional[float] = None
    # Una richiesta di modifica della cliente: il «prima», per decidere senza
    # dover andare a cercare l'appuntamento originale in calendario.
    replaces_appointment_id: Optional[int] = None
    replaces_start_time: Optional[datetime] = None
    replaces_collaborator_name: Optional[str] = None
    replaces_service_names: List[str] = []

    @classmethod
    def from_appointment(
        cls, a, whatsapp: bool = False, avviso_non_arrivato: Optional[str] = None,
    ) -> "AppointmentOutWithNames":
        """Project an ORM appointment, with `appointment_detail_loads()` applied
        to the query that fetched it. `whatsapp` is `avvisi_su_whatsapp(db)`,
        `avviso_non_arrivato` comes from `registro.avvisi_non_arrivati`."""
        out = cls.model_validate(a)
        out.client_name = f"{a.client.first_name} {a.client.last_name}" if a.client else ""
        out.client_phone = a.client.phone if a.client else None
        out.client_has_email = bool(a.client and a.client.email)
        out.avviso_non_arrivato = avviso_non_arrivato
        out.client_gets_whatsapp = bool(whatsapp and a.client and a.client.phone)
        out.collaborator_name = (
            f"{a.collaborator.first_name} {a.collaborator.last_name}" if a.collaborator else ""
        )
        # Booked order, not alphabetical: "Taglio + barba" is how it was sold.
        servizi = [s.service for s in a.appointment_services if s.service is not None]
        out.service_names = [s.name for s in servizi]
        out.service_colors = [s.color for s in servizi]
        out.total_price = sum(s.price_snapshot for s in a.appointment_services)
        incassi = incassi_validi(a.payments or [], PaymentType.service)
        if incassi:
            out.paid_amount = round(sum(float(p.amount) for p in incassi), 2)
            metodi = {p.method.value for p in incassi}
            out.paid_method = metodi.pop() if len(metodi) == 1 else PaymentMethod.mixed.value
        buoni = coperto_da_buoni(a)
        resta = max(0.0, round(out.total_price - buoni, 2))
        out.gift_card_amount = buoni
        out.settled = bool(incassi) or (buoni > 0 and resta == 0)
        out.amount_due = 0.0 if out.settled else resta
        prodotti = incassi_validi(a.payments or [], PaymentType.product)
        if prodotti:
            out.products_paid_amount = round(sum(float(p.amount) for p in prodotti), 2)
        prima = a.sostituisce if a.replaces_appointment_id else None
        if prima is not None:
            out.replaces_start_time = prima.start_time
            out.replaces_collaborator_name = (
                f"{prima.collaborator.first_name} {prima.collaborator.last_name}"
                if prima.collaborator else ""
            )
            out.replaces_service_names = [
                s.service.name for s in prima.appointment_services if s.service is not None
            ]
        return out


class PortalAppointmentOut(BaseModel):
    """L'appuntamento come lo vede la cliente dal portale.

    Scritto come **elenco di campi permessi** e non come sottrazione da
    `AppointmentOutWithNames`, ed è la differenza che conta: così un campo
    nuovo sul modello non finisce nel portale per distrazione, ma solo se
    qualcuno lo aggiunge qui apposta.

    Due campi restano fuori e sono i due che il salone scrive per sé:

    - `visit_notes` — «colore 7.3, capello in difficoltà, la prossima volta
      niente decolorante». Finché nessuna schermata lo riempiva la fuga era
      teorica; da adesso che si scrive davvero, sarebbe la cliente a leggersi
      gli appunti interni del salone.
    - `notes` — la nota presa al momento della prenotazione, che dal
      calendario è il salone a scrivere.

    `rejection_reason` invece resta: è la spiegazione di un rifiuto, ed è
    scritta per essere letta da chi l'ha subito.
    """

    model_config = {"from_attributes": True}

    id: int
    # C'è perché è il suo: non rivela niente che la cliente non possieda già,
    # ed è il campo su cui `test_auth_boundaries` verifica che dal portale non
    # esca l'appuntamento di un'altra. Toglierlo non avrebbe chiuso niente,
    # avrebbe solo tolto la prova a un test di sicurezza.
    client_id: int
    collaborator_id: int
    start_time: datetime
    end_time: datetime
    status: AppointmentStatus
    origin: AppointmentOrigin
    rejection_reason: Optional[str] = None
    alternative_time: Optional[datetime] = None
    created_at: datetime

    # La richiesta di modifica di un altro suo appuntamento, se lo è.
    replaces_appointment_id: Optional[int] = None

    collaborator_name: str = ""
    service_names: List[str] = []
    # Gli id, oltre ai nomi: per ripartire da qui quando la cliente modifica.
    service_ids: List[int] = []
    total_price: float = 0.0
    # Fin quando può modificare o annullare da sola (preavviso delle
    # impostazioni); `None` = nessun limite, come per una richiesta mai
    # confermata, che si ritira sempre. La riempie la rotta che elenca.
    change_deadline: Optional[datetime] = None

    @classmethod
    def from_appointment(cls, a) -> "PortalAppointmentOut":
        out = cls.model_validate(a)
        out.collaborator_name = (
            f"{a.collaborator.first_name} {a.collaborator.last_name}" if a.collaborator else ""
        )
        out.service_names = [
            s.service.name for s in a.appointment_services if s.service is not None
        ]
        out.service_ids = [s.service_id for s in a.appointment_services]
        out.total_price = sum(s.price_snapshot for s in a.appointment_services)
        return out
