// ── Auth ──────────────────────────────────────────────────────────

export type UserRole = 'admin' | 'collaborator'

export interface User {
  id: number
  email: string
  role: UserRole
  is_active: boolean
  created_at: string
}

export interface TokenResponse {
  access_token: string
  refresh_token: string
  token_type: string
}

// ── Collaborator ──────────────────────────────────────────────────

export interface CollaboratorSchedule {
  id: number
  collaborator_id: number
  day_of_week: number
  start_time: string | null
  end_time: string | null
  is_working: boolean
}

export interface Collaborator {
  id: number
  first_name: string
  last_name: string
  phone: string | null
  email: string | null
  photo_url: string | null
  is_active: boolean
  visible_online: boolean
  color: string
  created_at: string
  schedules: CollaboratorSchedule[]
  service_ids: number[]
}

// ── Client ────────────────────────────────────────────────────────

export interface Client {
  id: number
  first_name: string
  last_name: string
  phone: string | null
  email: string | null
  birth_date: string | null
  notes: string | null
  is_active: boolean
  account_id: number | null
  /** L'email con cui entra nel portale, solo se non è quella della scheda. */
  portal_email?: string | null
  created_at: string
}

/** Cosa comporta unire due schede: restituito sia dall'anteprima sia
 *  dall'esecuzione, così l'interfaccia mostra prima e conferma dopo con la
 *  stessa forma di dati. */
export interface MergePreview {
  source: Client
  target: Client
  /** Righe per tabella: appointments, payments, waitlist_entries, … */
  moved: Record<string, number>
  filled_fields: string[]
  notes_merged: boolean
  account_moved: boolean
  total_rows: number
}

/** L'accesso al portale appena creato dal salone.
 *
 *  `temp_password` è in chiaro e arriva una volta sola, nella risposta alla
 *  chiamata che l'ha generata: a database ne resta solo l'hash. Non va messa
 *  in cache né in un log — si mostra, si consegna, e se si perde si rigenera. */
export interface PortalAccountCreated {
  client: Client
  email: string
  temp_password: string
}

// ── Service ───────────────────────────────────────────────────────

export interface Service {
  id: number
  name: string
  description: string | null
  price: number
  /** Durata totale, quella che vede la cliente. */
  duration_slots: number
  /** Slot di posa, in cui il collaboratore è libero. 0 = nessuna posa. */
  processing_slots: number
  /** Slot di lavoro prima che inizi la posa. */
  slots_before_processing: number
  category: string
  bookable_online: boolean
  is_active: boolean
  /** `#rrggbb` del blocco in calendario; null = neutro. */
  color?: string | null
  created_at: string
}

// ── Appointment ───────────────────────────────────────────────────

export type AppointmentStatus =
  | 'pending'
  | 'confirmed'
  | 'rejected'
  | 'rescheduled'
  | 'completed'
  | 'cancelled'

export type AppointmentOrigin = 'salon' | 'online'

export interface AppointmentServiceItem {
  id: number
  service_id: number
  price_snapshot: number
}

export interface Appointment {
  id: number
  client_id: number
  collaborator_id: number
  start_time: string
  end_time: string
  status: AppointmentStatus
  origin: AppointmentOrigin
  notes: string | null
  visit_notes: string | null
  rejection_reason: string | null
  alternative_time: string | null
  reminder_sent: boolean
  created_at: string
  appointment_services: AppointmentServiceItem[]
  // enriched fields
  client_name?: string
  client_phone?: string | null
  /** Se rifiuto, annullamento e spostamento le arrivano per email. */
  client_has_email?: boolean
  client_gets_whatsapp?: boolean
  /** Il tipo dell'ultimo avviso, se non le è arrivato da nessuna parte. */
  avviso_non_arrivato?: string | null
  collaborator_name?: string
  total_price?: number
  /** Incassato per i servizi, e come ('contanti' | 'carta' | 'misto'); null se non ancora. */
  paid_amount?: number | null
  paid_method?: string | null
  /** Scalato da buoni regalo per questa visita. */
  gift_card_amount?: number
  /** Quanto resta da incassare per i servizi, tolti i buoni; 0 se saldata. */
  amount_due?: number
  /** Incassata, o coperta per intero da un buono. */
  settled?: boolean
  /** Incassato per i prodotti venduti a questa visita; null se nessuno. */
  products_paid_amount?: number | null
  /** Richiesta di modifica di un altro appuntamento: quale, e il suo «prima». */
  replaces_appointment_id?: number | null
  replaces_start_time?: string | null
  replaces_collaborator_name?: string | null
  replaces_service_names?: string[]
  /** Dal portale: gli id dei servizi, e fin quando si può modificare o annullare. */
  service_ids?: number[]
  change_deadline?: string | null
  service_names?: string[]
  /** Allineati a `service_names`; null per un servizio senza colore. */
  service_colors?: (string | null)[]
}

// ── Product ───────────────────────────────────────────────────────

export interface Product {
  id: number
  name: string
  description: string | null
  supplier: string | null
  purchase_price: number
  sale_price: number
  category: string
  quantity: number
  min_quantity: number
  photo_url: string | null
  is_active: boolean
  created_at: string
}

export type MovementType = 'carico' | 'scarico' | 'vendita'

export interface ProductMovement {
  id: number
  product_id: number
  type: MovementType
  quantity: number
  notes: string | null
  appointment_id: number | null
  created_at: string
}

// ── Payment ───────────────────────────────────────────────────────

export type PaymentMethod = 'contanti' | 'carta' | 'misto'
/** `gift card` è la vendita di un buono: credito venduto, non lavoro svolto.
 *  Tenerlo separato evita che il mese in cui se ne vendono dieci sembri un
 *  mese di servizi record. */
export type PaymentType = 'servizio' | 'prodotto' | 'gift card'

export interface Payment {
  id: number
  client_id: number | null
  appointment_id: number | null
  amount: number
  method: PaymentMethod
  type: PaymentType
  date: string
  notes: string | null
  cash_amount: number | null
  card_amount: number | null
  /** L'incasso che questa riga storna, se è uno storno. */
  reverses_payment_id: number | null
  reversed: boolean
}

// ── Expense ───────────────────────────────────────────────────────

export interface Expense {
  id: number
  description: string
  amount: number
  category: string
  date: string
  notes: string | null
  created_at: string
}

// ── Absence ───────────────────────────────────────────────────────

export type AbsenceType = 'ferie' | 'permesso' | 'malattia' | 'altro'

export interface Absence {
  id: number
  collaborator_id: number
  start_date: string
  end_date: string
  /** Fascia oraria del permesso. Entrambe null = giornata intera. */
  start_time: string | null
  end_time: string | null
  type: AbsenceType
  notes: string | null
  created_at: string
}

// ── ExtraWorkDay ──────────────────────────────────────────────────

export interface ExtraWorkDay {
  id: number
  collaborator_id: number
  date: string
  start_time: string
  end_time: string
  notes: string | null
  created_at: string
}

// ── BookingConfig ─────────────────────────────────────────────────

/** Un periodo di chiusura del salone, estremi compresi ("yyyy-MM-dd"). */
export interface ChiusuraSalone {
  dal: string
  al: string
  nota: string
}

/** Solo i giorni di chiusura: quello che il calendario chiede per tutto lo
    staff (`GET /admin/settings/chiusure`). */
export interface Chiusure {
  closed_weekdays: number[]
  closed_dates: ChiusuraSalone[]
}

export interface BookingConfig {
  id: number
  is_enabled: boolean
  min_advance_hours: number
  max_advance_days: number
  min_cancel_hours: number
  closed_weekdays: number[]
  closed_dates: ChiusuraSalone[]
  whatsapp_enabled: boolean
  whatsapp_reminder_hours: number
  whatsapp_booking_message: string | null
  whatsapp_reminder_message: string | null
  updated_at: string
}

// ── Pagination ────────────────────────────────────────────────────

export interface PaginatedResponse<T> {
  items: T[]
  total: number
  page: number
  page_size: number
  pages: number
}

// ── Dashboard ─────────────────────────────────────────────────────

export interface DashboardStats {
  period: string
  /** Primo e ultimo giorno del periodo ("yyyy-MM-dd"). */
  dal: string
  al: string
  /** Il periodo contiene oggi: i conti arrivano fino ad adesso. */
  in_corso: boolean
  total_revenue: number
  cash_revenue: number
  card_revenue: number
  service_revenue: number
  product_revenue: number
  gift_card_revenue: number
  total_expenses: number
  net_margin: number
  appointment_count: number
  pending_appointments: number
}


// ── Messaging ─────────────────────────────────────────────────────

export type FilterType = 'all' | 'product_buyers' | 'inactive' | 'birthday_month'

export interface MessageFilter {
  type: FilterType
  product_id?: number
  inactive_days?: number
  birthday_month?: number
}

export type MessageChannel = 'email' | 'whatsapp' | 'both'

export interface SendMessageRequest {
  subject: string
  body: string
  filter: MessageFilter
  channel?: MessageChannel
  /** Lo stesso messaggio allo stesso gruppo entro un giorno: solo se chiesto apposta. */
  ripeti?: boolean
}

export interface MessageRecipient {
  id: number
  first_name: string
  last_name: string
  email: string | null
  phone: string | null
}

export interface PreviewResponse {
  count: number
  recipients: MessageRecipient[]
  via_email: number
  via_whatsapp: number
  raggiungibili: number
}

/** Un invio e a che punto è: lo lavora il server, anche a pagina chiusa. */
export interface InvioMassa {
  id: number
  creato_il: string
  canale: MessageChannel
  oggetto: string
  testo: string
  in_corso: boolean
  totale: number
  da_inviare: number
  inviati: number
  saltati: number
  errori: number
  incerti: number
  email: number
  whatsapp: number
}

// ── Waitlist ──────────────────────────────────────────────────────

export type WaitlistStatus = 'waiting' | 'notified' | 'fulfilled' | 'cancelled'

export interface WaitlistEntry {
  id: number
  client_id: number
  service_id: number
  collaborator_id: number | null
  preferred_date: string | null
  notes: string | null
  status: WaitlistStatus
  notified_at: string | null
  created_at: string
}

export interface WaitlistEntryWithNames extends WaitlistEntry {
  client_name: string
  service_name: string
  collaborator_name: string | null
  client_phone: string | null
  client_has_email: boolean
}

export interface WaitlistCreate {
  service_id: number
  collaborator_id?: number | null
  preferred_date?: string | null
  notes?: string | null
}

// ── WhatsApp inbox ────────────────────────────────────────────────

export type MessageDirection = 'inbound' | 'outbound'
export type MessageStatus = 'received' | 'queued' | 'sent' | 'failed'

/** Un allegato: il tipo e la posizione. Il file si chiede a `getChatMedia`. */
export interface ChatMedia {
  index: number
  content_type: string
}

export interface ChatMessage {
  id: number
  direction: MessageDirection
  /** Vuoto per una foto o un vocale mandati senza testo. */
  body: string
  status: MessageStatus
  error?: string | null
  sent_by_user_id?: number | null
  created_at: string
  media?: ChatMedia[]
}

export interface Conversation {
  id: number
  phone: string
  client_id?: number | null
  contact_name?: string | null
  last_message_at?: string | null
  last_inbound_at?: string | null
  unread_count: number
  is_archived: boolean
  display_name: string
  last_message_preview?: string | null
  /** Meta only allows free text within 24h of the client's last message. */
  can_reply_freely: boolean
  window_expires_at?: string | null
}

export interface ConversationDetail extends Conversation {
  messages: ChatMessage[]
  /** Ce ne sono di più vecchi, da chiedere con `prima_di`. */
  altri_messaggi: boolean
  /** Le schede in uso col numero della chat. Più di una: il nome lo sceglie il salone. */
  schede_stesso_numero: { id: number; nome: string }[]
}

export interface ChatChannelStatus {
  mode: 'not_configured' | 'sandbox' | 'production'
  is_live: boolean
  from_number?: string | null
  reply_window_hours: number
}

// ── Team (accessi staff) ──────────────────────────────────────────

export interface TeamMember {
  id: number
  email: string
  role: UserRole
  is_active: boolean
  created_at: string
  collaborator_id?: number | null
  collaborator_name?: string | null
}

/** Un telefono su cui una persona è entrata con l'app. */
export interface AppSession {
  id: number
  piattaforma: string
  dispositivo?: string | null
  versione_app?: string | null
  creata_il: string
  ultimo_uso: string
}

// ── Gift card ─────────────────────────────────────────────────────

/** Ricavato da saldo, scadenza e annullamento: non è una colonna. */
export type GiftCardStatus = 'attiva' | 'esaurita' | 'scaduta' | 'annullata'

export interface GiftCardRedemption {
  id: number
  amount: number
  appointment_id: number | null
  /** «05/08/2026 · Laura Ricci», composta dal server per non dover risolvere
   *  un id per ogni riga dello storico. */
  appointment_label: string | null
  notes: string | null
  created_at: string
  /** Lo storno di un prelievo ha importo negativo e punta a quello. */
  reverses_redemption_id: number | null
  reversed: boolean
}

export interface GiftCard {
  id: number
  code: string
  initial_amount: number
  balance: number
  recipient_name: string
  recipient_email: string
  message: string | null
  purchaser_client_id: number | null
  purchaser_name: string | null
  expires_at: string
  payment_id: number | null
  email_sent_at: string | null
  cancelled_at: string | null
  cancel_reason: string | null
  created_at: string
  status: GiftCardStatus
  refund_amount: number | null
  redemptions: GiftCardRedemption[]
}

// ── Registro messaggi ─────────────────────────────────────────────

/** Una riga del registro dei messaggi inviati (`/api/admin/registro-messaggi`). */
export interface VoceRegistro {
  id: number
  creato_il: string
  canale: 'email' | 'whatsapp'
  tipo: string
  tipo_etichetta: string
  destinatario: string
  client_id: number | null
  cliente_nome: string | null
  appointment_id: number | null
  oggetto: string | null
  /** Vuoto per codici di verifica, reset e buoni: non si conservano. */
  testo: string | null
  formato: 'template' | 'testo_libero' | null
  stato: 'inviato' | 'consegnato' | 'letto' | 'non_consegnato' | 'errore'
  errore: string | null
  stato_aggiornato_il: string | null
}
