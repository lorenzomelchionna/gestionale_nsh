import axios from 'axios'
import type {
  TokenResponse, User, Collaborator, CollaboratorSchedule,
  Client, Service, Appointment, Product, ProductMovement,
  Payment, Expense, Absence, ExtraWorkDay, BookingConfig, Chiusure, DashboardStats,
  PaginatedResponse, VoceRegistro,
} from '@/types'

import { statoErrore } from '@/utils/errori'

const API_BASE = import.meta.env.VITE_API_URL || ''

// Niente `Content-Type` di default, ed è una correzione, non una dimenticanza.
//
// Con `application/json` imposto qui, axios lo mandava su **ogni** richiesta —
// compresi gli upload di file. Un corpo `FormData` ha bisogno che sia il
// browser a scrivere l'intestazione, perché solo lui conosce il `boundary` che
// separa le parti: con l'intestazione già scritta a mano il boundary non c'è,
// il server non trova nessun campo e risponde `422 Field required`. È
// esattamente l'errore che compariva caricando la foto di un prodotto.
//
// Toglierlo non cambia niente per le chiamate JSON: quando il corpo è un
// oggetto, axios mette `application/json` da sé. Cambia solo per i corpi che
// quell'intestazione non la vogliono.
const api = axios.create({
  baseURL: `${API_BASE}/api`,
})

/**
 * Rende assoluto un percorso che arriva dal server, tipo `photo_url`.
 *
 * **Serve perché un `<img src>` non passa da axios.** Le chiamate API hanno
 * `API_BASE` davanti; un tag `<img>` no, quindi un percorso come
 * `/api/public/product-images/…` il browser lo risolve sull'origine da cui è
 * servita la pagina — che in produzione è il frontend, un servizio diverso dal
 * backend.
 *
 * E lì non dà nemmeno un errore pulito: il frontend è una SPA, quindi a
 * qualunque percorso sconosciuto risponde **`200` con `index.html`**. Il
 * browser riceve una pagina HTML dove si aspettava un'immagine, non riesce a
 * decodificarla e mostra l'icona di immagine rotta — senza niente in console,
 * perché lo stato è 200. In sviluppo non si vedeva: lì il proxy di Vite gira
 * `/api` sul backend, quindi il percorso nudo funziona per caso.
 *
 * Le anteprime locali (`blob:`) e gli URL già assoluti passano intatti: una
 * `blob:` con un'origine davanti diventerebbe irraggiungibile.
 */
export const mediaUrl = (percorso: string | null | undefined): string | undefined => {
  if (!percorso) return undefined
  if (/^(https?:|blob:|data:)/i.test(percorso)) return percorso
  return `${API_BASE}${percorso}`
}

/**
 * Un elenco paginato, **tutto**: la prima pagina, poi le altre in parallelo.
 *
 * Le rotte di elenco del backend sono paginate (20 prodotti per volta, 50
 * incassi…), ma le schermate che le usavano chiedevano solo la prima pagina e
 * non avevano modo di sfogliare: oltre quella soglia i record c'erano nel
 * database e sullo schermo no. Il 2026-10-08 Flavia: «li carico faccio salva
 * e non escono, si è fermato a 20» — il 21° prodotto in ordine alfabetico
 * finiva a pagina 2. Lo stesso valeva, in silenzio, per la Cassa e le Spese,
 * che sommano lato browser solo quello che ricevono: oltre il cinquantesimo
 * incasso del periodo il totale era sbagliato.
 *
 * Restituisce la stessa forma di una pagina, con dentro tutti gli elementi,
 * così chi la usa continua a leggere `data.items`. `perPagina` è il massimo
 * che la rotta accetta: meno giri, e nessun 422.
 */
async function tutteLePagine<T>(
  url: string, params: object | undefined, perPagina: number,
): Promise<PaginatedResponse<T>> {
  const pagina = (page: number) =>
    api.get<PaginatedResponse<T>>(url, { params: { ...params, page, page_size: perPagina } })
      .then(r => r.data)
  const prima = await pagina(1)
  if (prima.pages <= 1) return prima
  const altre = await Promise.all(
    Array.from({ length: prima.pages - 1 }, (_, i) => pagina(i + 2)),
  )
  const items = [prima, ...altre].flatMap(p => p.items)
  return { ...prima, items, page: 1, page_size: items.length, pages: 1 }
}

// ── Token management ──────────────────────────────────────────────

let accessToken: string | null = localStorage.getItem('access_token')
let refreshToken: string | null = localStorage.getItem('refresh_token')

export const setTokens = (tokens: TokenResponse) => {
  accessToken = tokens.access_token
  refreshToken = tokens.refresh_token
  localStorage.setItem('access_token', tokens.access_token)
  localStorage.setItem('refresh_token', tokens.refresh_token)
}

export const clearTokens = () => {
  accessToken = null
  refreshToken = null
  localStorage.removeItem('access_token')
  localStorage.removeItem('refresh_token')
}

/** Un'altra scheda è uscita, entrata o ha rinnovato: qui valgono gli stessi
    token, non quelli letti all'apertura. */
export const rileggiTokens = () => {
  accessToken = localStorage.getItem('access_token')
  refreshToken = localStorage.getItem('refresh_token')
}

export const sessioneAperta = () => localStorage.getItem('refresh_token') !== null

/** Cosa fare quando il server dice che la sessione è finita. La imposta
    `authStore`, che importa questo file: qui non lo si può importare. */
let allaFine: () => void = clearTokens
export const quandoSessioneFinisce = (fn: () => void) => { allaFine = fn }

/** Il rinnovo ha risposto «no»: la sessione è finita davvero. Rete caduta,
    502 e 429 no — lì i token sono buoni e fra un momento si riprova. */
export const rinnovoRifiutato = (err: unknown) => [401, 403].includes(statoErrore(err) ?? 0)

/** Uno alla volta: se scadono insieme cinque richieste, le altre aspettano. */
let rinnovoInCorso: Promise<string> | null = null

const rinnovaSessione = (): Promise<string> => {
  if (!rinnovoInCorso) {
    const usato = refreshToken
    rinnovoInCorso = axios
      .post<TokenResponse>(`${API_BASE}/api/admin/auth/refresh`, { refresh_token: usato })
      .then(({ data }) => {
        // Nel frattempo si è usciti: i token non si riscrivono.
        if (refreshToken !== usato) throw new Error('sessione chiusa durante il rinnovo')
        setTokens(data)
        return data.access_token
      })
      .finally(() => { rinnovoInCorso = null })
  }
  return rinnovoInCorso
}

// Inject auth header
api.interceptors.request.use((config) => {
  if (accessToken) {
    config.headers.Authorization = `Bearer ${accessToken}`
  }
  return config
})

// Auto-refresh on 401
api.interceptors.response.use(
  (res) => res,
  async (error) => {
    const original = error.config
    if (error.response?.status === 401 && !original._retry && refreshToken) {
      original._retry = true
      let nuovo: string
      try {
        nuovo = await rinnovaSessione()
      } catch (rifiuto) {
        if (rinnovoRifiutato(rifiuto)) {
          allaFine()
          window.location.href = '/login'
        }
        // Se è solo caduta la rete si torna quell'errore, non il 401: è
        // quello che fa disegnare il calendario dalla copia offline.
        return Promise.reject(rifiuto)
      }
      original.headers.Authorization = `Bearer ${nuovo}`
      return api(original)
    }
    return Promise.reject(error)
  }
)

// ── Admin Auth ────────────────────────────────────────────────────

export const adminLogin = (email: string, password: string) =>
  api.post<TokenResponse>('/admin/auth/login', { email, password }).then(r => r.data)

export const getMe = () =>
  api.get<User>('/admin/auth/me').then(r => r.data)

// ── Collaborators ─────────────────────────────────────────────────

export const getCollaborators = (params?: { active_only?: boolean }) =>
  tutteLePagine<Collaborator>('/admin/collaborators', params, 100)

export const getCollaborator = (id: number) =>
  api.get<Collaborator>(`/admin/collaborators/${id}`).then(r => r.data)

export const createCollaborator = (data: Partial<Collaborator>) =>
  api.post<Collaborator>('/admin/collaborators', data).then(r => r.data)

/** Disattivare chi ha appuntamenti futuri risponde 409, `motivo:
    'appuntamenti_futuri'`, finché non si passa `ancheConAppuntamenti`. */
export const updateCollaborator = (
  id: number, data: Partial<Collaborator>, ancheConAppuntamenti = false,
) =>
  api.put<Collaborator>(`/admin/collaborators/${id}`, data, {
    params: ancheConAppuntamenti ? { anche_con_appuntamenti: true } : undefined,
  }).then(r => r.data)

/** The whole left-to-right calendar order, as every collaborator's id. */
export const reorderCollaborators = (ids: number[]) =>
  api.put('/admin/collaborators/order', { ids })

export const deleteCollaborator = (id: number) =>
  api.delete(`/admin/collaborators/${id}`)

export const updateCollaboratorSchedule = (id: number, schedules: Partial<CollaboratorSchedule>[]) =>
  api.put<CollaboratorSchedule[]>(`/admin/collaborators/${id}/schedule`, schedules).then(r => r.data)

export const updateCollaboratorServices = (id: number, service_ids: number[]) =>
  api.put<Collaborator>(`/admin/collaborators/${id}/services`, service_ids).then(r => r.data)

// ── Clients ───────────────────────────────────────────────────────

export const getClients = (params?: { page?: number; page_size?: number; search?: string; active_only?: boolean }) =>
  api.get<PaginatedResponse<Client>>('/admin/clients', { params }).then(r => r.data)

/** Tutte le clienti attive, per sceglierne una senza cercarla sul server. */
export const getAllClients = () =>
  tutteLePagine<Client>('/admin/clients', undefined, 500)

export const getClient = (id: number) =>
  api.get<Client>(`/admin/clients/${id}`).then(r => r.data)

export const createClient = (data: Partial<Client>) =>
  api.post<Client>('/admin/clients', data).then(r => r.data)

export const updateClient = (id: number, data: Partial<Client>) =>
  api.put<Client>(`/admin/clients/${id}`, data).then(r => r.data)

/** Le schede eliminate, per ripristinarle. */
export const getDeletedClients = (params?: { page?: number; search?: string }) =>
  api.get<PaginatedResponse<Client>>('/admin/clients/deleted', { params }).then(r => r.data)

export const restoreClient = (id: number) =>
  api.post<Client>(`/admin/clients/${id}/restore`).then(r => r.data)

/** Soft delete: the record leaves every list, its history stays. */
export const deleteClient = (id: number) =>
  api.delete(`/admin/clients/${id}`)

export const getClientAppointments = (id: number) =>
  api.get<Appointment[]>(`/admin/clients/${id}/appointments`).then(r => r.data)

import type { MergePreview, PortalAccountCreated } from '@/types'

/** Cosa comporterebbe unire `sourceId` dentro `targetId`. Non tocca niente. */
export const previewClientMerge = (targetId: number, sourceId: number) =>
  api.get<MergePreview>(`/admin/clients/${targetId}/merge-preview`, {
    params: { source_id: sourceId },
  }).then(r => r.data)

/** Unisce le due schede: `sourceId` confluisce in `targetId`, che resta.
 *  Non si annulla — chiamarla solo dopo aver mostrato l'anteprima. */
export const mergeClients = (targetId: number, sourceId: number) =>
  api.post<MergePreview>(`/admin/clients/${targetId}/merge`, { source_id: sourceId })
    .then(r => r.data)

/** Imposta la password del portale per una cliente che non riesce più a entrare. */
export const resetClientPassword = (id: number, new_password: string) =>
  api.post(`/admin/clients/${id}/reset-password`, { new_password }).then(r => r.data)

/** Crea l'accesso al portale per una cliente iscritta al banco.
 *
 *  `temp_password` arriva in chiaro **solo qui** e non è più recuperabile:
 *  a database ne resta l'hash. Va mostrata subito a chi sta al banco, e se si
 *  perde si rigenera con `resetClientPassword`. */
export const createClientPortalAccount = (id: number) =>
  api.post<PortalAccountCreated>(`/admin/clients/${id}/portal-account`)
    .then(r => r.data)

// ── Services ──────────────────────────────────────────────────────

export const getServices = (params?: { active_only?: boolean }) =>
  tutteLePagine<Service>('/admin/services', params, 200)

export const createService = (data: Partial<Service>) =>
  api.post<Service>('/admin/services', data).then(r => r.data)

export const updateService = (id: number, data: Partial<Service>) =>
  api.put<Service>(`/admin/services/${id}`, data).then(r => r.data)

export const deleteService = (id: number) =>
  api.delete(`/admin/services/${id}`)

// ── Appointments ──────────────────────────────────────────────────

export const getAppointments = (params?: {
  date_from?: string; date_to?: string;
  collaborator_id?: number; client_id?: number; status?: string;
  /** Nome, cognome o telefono della cliente. Minimo due caratteri. */
  search?: string;
  /** `asc` per il calendario, `desc` per l'elenco storico. */
  order?: 'asc' | 'desc';
  page?: number; page_size?: number
}) =>
  api.get<PaginatedResponse<Appointment>>('/admin/appointments', { params }).then(r => r.data)

/**
 * Tutti gli appuntamenti di un intervallo, per il calendario. Con una sola
 * pagina da 200 una settimana piena di tutto il salone poteva restare
 * tagliata: gli appuntamenti oltre il duecentesimo non comparivano e quelle
 * ore sembravano libere.
 */
export const getAppointmentsInRange = (params: {
  date_from: string; date_to: string; collaborator_id?: number
}) => tutteLePagine<Appointment>('/admin/appointments', params, 200)

export const getPendingAppointments = () =>
  api.get<Appointment[]>('/admin/appointments/pending').then(r => r.data)

/** Un 409 torna in due casi: salone chiuso (un admin insiste con
    `forzaChiusura`), oppure persona già impegnata, `motivo: 'sovrapposizione'`
    (si insiste rimandando senza `controlla`). */
export interface OpzioniSalvataggio { forzaChiusura?: boolean; controlla?: boolean }

const parametriSalvataggio = ({ forzaChiusura, controlla }: OpzioniSalvataggio) => ({
  forza_chiusura: forzaChiusura || undefined,
  controlla_sovrapposizioni: controlla || undefined,
})

export const createAppointment = (data: {
  client_id: number; collaborator_id: number;
  start_time: string; end_time: string;
  service_ids: number[]; notes?: string
}, opzioni: OpzioniSalvataggio = {}) =>
  api.post<Appointment>('/admin/appointments', data, {
    params: parametriSalvataggio(opzioni),
  }).then(r => r.data)

export const updateAppointment = (
  id: number, data: Partial<Appointment> & { service_ids?: number[] }, opzioni: OpzioniSalvataggio = {},
) =>
  api.put<Appointment>(`/admin/appointments/${id}`, data, {
    params: parametriSalvataggio(opzioni),
  }).then(r => r.data)

export const confirmAppointment = (id: number) =>
  api.post<Appointment>(`/admin/appointments/${id}/confirm`).then(r => r.data)

export const rejectAppointment = (id: number, reason?: string) =>
  api.post<Appointment>(`/admin/appointments/${id}/reject`, { reason }).then(r => r.data)

export const rescheduleAppointment = (id: number, alternative_time: string) =>
  api.post<Appointment>(`/admin/appointments/${id}/reschedule`, { alternative_time }).then(r => r.data)

export const cancelAppointment = (id: number, reason?: string) =>
  api.post<Appointment>(`/admin/appointments/${id}/cancel`, { reason }).then(r => r.data)

/** Chiude la visita, con la nota se è stata scritta. Il corpo è facoltativo:
 *  senza nota resta un clic solo, che è come si usa a salone pieno. */
/** Chiude la visita e registra l'incasso, in un passo. Solo admin. */
export const checkoutAppointment = (id: number, data: {
  method: 'contanti' | 'carta'; amount: number; visit_notes?: string
  /** Venduti a fine visita: incassati a parte (tipo «prodotto») e scalati. */
  products?: { product_id: number; quantity: number; unit_price: number }[]
}) =>
  api.post<Appointment>(`/admin/appointments/${id}/checkout`, data).then(r => r.data)

export const completeAppointment = (id: number, visit_notes?: string) =>
  api.post<Appointment>(
    `/admin/appointments/${id}/complete`,
    visit_notes ? { visit_notes } : undefined,
  ).then(r => r.data)

// ── Availability ──────────────────────────────────────────────────

export const getAvailability = (params: {
  collaborator_id: number; target_date: string; duration_slots: number
}) =>
  api.get<string[]>('/admin/availability', { params }).then(r => r.data)

// ── Products ──────────────────────────────────────────────────────

export const getProducts = (params?: { low_stock?: boolean; active_only?: boolean }) =>
  tutteLePagine<Product>('/admin/products', params, 100)

export const createProduct = (data: Partial<Product>) =>
  api.post<Product>('/admin/products', data).then(r => r.data)

export const updateProduct = (id: number, data: Partial<Product>) =>
  api.put<Product>(`/admin/products/${id}`, data).then(r => r.data)

export const addProductMovement = (data: {
  product_id: number; type: string; quantity: number; notes?: string
}) =>
  api.post<ProductMovement>('/admin/products/movements', data).then(r => r.data)

/** Attach or replace a product photo. Returns the product with its new
    `photo_url`; the server resizes and re-encodes, so the file goes up as it
    came off the phone. */
export const setProductImage = (id: number, file: File) => {
  const body = new FormData()
  body.append('file', file)
  // No explicit Content-Type: the browser has to add the multipart boundary,
  // and setting the header by hand strips it.
  return api.put<Product>(`/admin/products/${id}/image`, body).then(r => r.data)
}

export const deleteProductImage = (id: number) =>
  api.delete<Product>(`/admin/products/${id}/image`).then(r => r.data)

// ── Payments ──────────────────────────────────────────────────────

export const getPayments = (params?: { date_from?: string; date_to?: string }) =>
  tutteLePagine<Payment>('/admin/payments', params, 200)

export const createPayment = (data: {
  appointment_id?: number; client_id?: number;
  amount: number; method: string; type: string; notes?: string;
  cash_amount?: number | null; card_amount?: number | null;
  /** Vendita al banco: scalati dal magazzino; l'importo deve essere la loro somma. */
  products?: { product_id: number; quantity: number; unit_price: number }[]
}) =>
  api.post<Payment>('/admin/payments', data).then(r => r.data)

/** Una riga uguale e contraria: la visita si può incassare di nuovo e i
 *  prodotti tornano a magazzino. */
export const reversePayment = (id: number, reason: string) =>
  api.post<Payment>(`/admin/payments/${id}/reverse`, { reason }).then(r => r.data)

// ── Expenses ──────────────────────────────────────────────────────

export const getExpenses = (params?: { date_from?: string; date_to?: string; category?: string }) =>
  tutteLePagine<Expense>('/admin/expenses', params, 200)

export const createExpense = (data: Partial<Expense>) =>
  api.post<Expense>('/admin/expenses', data).then(r => r.data)

export const updateExpense = (id: number, data: Partial<Expense>) =>
  api.put<Expense>(`/admin/expenses/${id}`, data).then(r => r.data)

export const deleteExpense = (id: number) =>
  api.delete(`/admin/expenses/${id}`)

// ── Absences ──────────────────────────────────────────────────────

/** Le assenze di tutti i collaboratori che toccano l'intervallo, per il calendario. */
export const getAbsencesInRange = (start_date: string, end_date: string) =>
  api.get<Absence[]>('/admin/absences', { params: { start_date, end_date } }).then(r => r.data)

/** I giorni straordinari di tutti i collaboratori nell'intervallo, per la
    griglia del calendario (che altrimenti partirebbe sempre alle 8). */
export const getExtraDaysInRange = (start_date: string, end_date: string) =>
  api.get<ExtraWorkDay[]>('/admin/extra-days', { params: { start_date, end_date } }).then(r => r.data)

export const getAbsences = (collaborator_id: number) =>
  api.get<Absence[]>(`/admin/absences/${collaborator_id}`).then(r => r.data)

export const createAbsence = (data: Partial<Absence>) =>
  api.post<Absence>('/admin/absences', data).then(r => r.data)

export const deleteAbsence = (id: number) =>
  api.delete(`/admin/absences/${id}`)

// ── Extra Work Days ───────────────────────────────────────────────

export const getExtraWorkDays = (collaborator_id: number) =>
  api.get<ExtraWorkDay[]>(`/admin/extra-days/${collaborator_id}`).then(r => r.data)

export const createExtraWorkDay = (data: {
  collaborator_id: number; date: string; start_time: string; end_time: string; notes?: string
}) =>
  api.post<ExtraWorkDay>('/admin/extra-days', data).then(r => r.data)

export const deleteExtraWorkDay = (id: number) =>
  api.delete(`/admin/extra-days/${id}`)

// ── Settings ──────────────────────────────────────────────────────

export const getBookingConfig = () =>
  api.get<BookingConfig>('/admin/settings/booking').then(r => r.data)

/** Giorni di chiusura del salone, leggibili da tutto lo staff. */
export const getChiusure = () =>
  api.get<Chiusure>('/admin/settings/chiusure').then(r => r.data)

export const updateBookingConfig = (data: Partial<BookingConfig>) =>
  api.put<BookingConfig>('/admin/settings/booking', data).then(r => r.data)

// ── Dashboard ─────────────────────────────────────────────────────

/** `data`: un giorno del periodo da mostrare ("yyyy-MM-dd"); senza, quello in corso. */
export const getDashboardStats = (period: 'today' | 'week' | 'month' | 'year', data?: string) =>
  api.get<DashboardStats>('/admin/dashboard/stats', { params: { period, data } }).then(r => r.data)

/** `finoAl`: ultimo giorno del grafico ("yyyy-MM-dd"); senza, fino ad adesso. */
export const getRevenueChart = (days: number, finoAl?: string) =>
  api.get<{ date: string; total: number }[]>('/admin/dashboard/revenue-chart', { params: { days, fino_al: finoAl } }).then(r => r.data)

export interface YearlyChartEntry {
  month: string
  month_num: number
  revenue: number
  expenses: number
  net_margin: number
  appointments: number
}

export const getYearlyChart = (year?: number) =>
  api.get<YearlyChartEntry[]>('/admin/dashboard/yearly-chart', { params: year ? { year } : {} }).then(r => r.data)

// ── Messaging ─────────────────────────────────────────────────────

import type { SendMessageRequest, PreviewResponse, InvioMassa } from '@/types'

export const previewMessage = (data: SendMessageRequest) =>
  api.post<PreviewResponse>('/admin/messaging/preview', data).then(r => r.data)

export const sendMessage = (data: SendMessageRequest) =>
  api.post<InvioMassa>('/admin/messaging/send', data).then(r => r.data)

export const getInvii = () =>
  api.get<InvioMassa[]>('/admin/messaging/invii').then(r => r.data)

// ── Waitlist ──────────────────────────────────────────────────────

import type { WaitlistEntryWithNames, WaitlistCreate } from '@/types'

export const getWaitlist = (status?: string) =>
  api.get<WaitlistEntryWithNames[]>('/admin/waitlist', { params: status ? { status } : {} }).then(r => r.data)

export const createWaitlistEntry = (client_id: number, data: WaitlistCreate) =>
  api.post<WaitlistEntryWithNames>('/admin/waitlist', data, { params: { client_id } }).then(r => r.data)

/** Manda l'avviso, o con `solo_segna` segna che l'ha sentita il salone.
    `via` dice da dove è partito. */
export const notifyWaitlistEntry = (id: number, data: { testo?: string; solo_segna?: boolean }) =>
  api.post<WaitlistEntryWithNames & { via: string[] }>(`/admin/waitlist/${id}/notify`, data).then(r => r.data)

export const fulfilWaitlistEntry = (id: number) =>
  api.patch<WaitlistEntryWithNames>(`/admin/waitlist/${id}/fulfil`).then(r => r.data)

export const deleteWaitlistEntry = (id: number) =>
  api.delete(`/admin/waitlist/${id}`).then(r => r.data)


// ── WhatsApp inbox ────────────────────────────────────────────────

import type { Conversation, ConversationDetail, ChatMessage, ChatChannelStatus } from '@/types'

export const getConversations = (archived = false) =>
  api.get<Conversation[]>('/admin/chat/conversations', { params: { archived } }).then(r => r.data)

/** Gli ultimi messaggi, o i più vecchi di `primaDi` (l'id di uno). */
export const getConversation = (id: number, primaDi?: number) =>
  api.get<ConversationDetail>(`/admin/chat/conversations/${id}`, { params: { prima_di: primaDi } })
    .then(r => r.data)

export const getChatStatus = () =>
  api.get<ChatChannelStatus>('/admin/chat/status').then(r => r.data)

/** L'ultimo messaggio arrivato, per gli avvisi: l'id cresce sempre, anche
    quando la conversazione si segna letta da sola perché è aperta. */
export interface ChatLatest {
  id: number
  conversation_id: number
  display_name: string
  preview: string
  created_at: string | null
}

export const getChatUnreadCount = () =>
  api.get<{ unread: number; ultimo: ChatLatest | null }>('/admin/chat/unread-count').then(r => r.data)

export const replyToConversation = (id: number, body: string) =>
  api.post<ChatMessage>(`/admin/chat/conversations/${id}/reply`, { body }).then(r => r.data)

/** Gli appuntamenti fra due giorni in Excel (solo amministratori). Date
    `yyyy-MM-dd`; senza, il backend usa da oggi a fra 30 giorni. */
export const exportAppointments = (dal?: string, al?: string) =>
  api.get<Blob>('/admin/appointments/export', {
    params: { ...(dal ? { dal } : {}), ...(al ? { al } : {}) },
    responseType: 'blob',
  }).then(r => {
    const nome = /filename="([^"]+)"/.exec(r.headers['content-disposition'] ?? '')?.[1]
    return { file: r.data, nome: nome ?? 'appuntamenti.xlsx' }
  })

/** Il file di un allegato, preso dal backend: l'URL di Twilio vuole le
    credenziali dell'account, e la pagina non le ha. */
export const getChatMedia = (messageId: number, index: number) =>
  api.get<Blob>(`/admin/chat/messages/${messageId}/media/${index}`, { responseType: 'blob' })
    .then(r => r.data)

/** Collega la chat a una delle schede che hanno il suo numero. */
export const linkConversationClient = (id: number, clientId: number) =>
  api.put<ConversationDetail>(`/admin/chat/conversations/${id}/client`, { client_id: clientId })
    .then(r => r.data)

/** Per sempre: conversazione e messaggi. Solo admin. */
export const deleteConversation = (id: number) =>
  api.delete(`/admin/chat/conversations/${id}`)

export const setConversationArchived = (id: number, archived: boolean) =>
  api.patch<Conversation>(`/admin/chat/conversations/${id}/archive`, null, {
    params: { archived },
  }).then(r => r.data)


// ── Team (accessi staff) ──────────────────────────────────────────

import type { AppSession, TeamMember, UserRole } from '@/types'

export const getTeam = () =>
  api.get<TeamMember[]>('/admin/team').then(r => r.data)

export const createTeamMember = (data: {
  email: string; password: string; role?: UserRole; collaborator_id?: number | null
}) => api.post<TeamMember>('/admin/team', data).then(r => r.data)

export const updateTeamMember = (id: number, data: Partial<Pick<TeamMember, 'email' | 'is_active' | 'role'>>) =>
  api.put<TeamMember>(`/admin/team/${id}`, data).then(r => r.data)

export const resetTeamPassword = (id: number, new_password: string) =>
  api.post(`/admin/team/${id}/reset-password`, { new_password }).then(r => r.data)

export const changeOwnPassword = (current_password: string, new_password: string) =>
  api.post<TokenResponse>('/admin/team/me/password', { current_password, new_password })
    // I token di prima non valgono più, nemmeno qui.
    .then(r => { setTokens(r.data) })

/** I telefoni con l'app collegata all'account di questa persona. */
export const getAppSessions = (userId: number) =>
  api.get<AppSession[]>(`/admin/team/${userId}/app-sessions`).then(r => r.data)

export const closeAppSession = (userId: number, sessionId: number) =>
  api.delete(`/admin/team/${userId}/app-sessions/${sessionId}`).then(r => r.data)

// ── Gift card ─────────────────────────────────────────────────────

import type { GiftCard, GiftCardStatus, PaymentMethod } from '@/types'

export const getGiftCards = (params?: {
  search?: string; status?: GiftCardStatus; page?: number; page_size?: number
}) => api.get<PaginatedResponse<GiftCard>>('/admin/gift-cards', { params }).then(r => r.data)

/** Tutti quelli spendibili, su ogni pagina: per il credito da onorare. */
export const getGiftCardsAttive = () =>
  tutteLePagine<GiftCard>('/admin/gift-cards', { status: 'attiva' }, 200)

/** Cerca il buono come arriva al banco: un codice letto da un'email.
 *  Maiuscole, spazi e trattini non contano, ci pensa il server. */
export const getGiftCardByCode = (code: string) =>
  api.get<GiftCard>(`/admin/gift-cards/by-code/${encodeURIComponent(code)}`).then(r => r.data)

export const createGiftCard = (data: {
  amount: number
  recipient_name: string
  recipient_email: string
  message?: string
  purchaser_client_id?: number
  purchaser_name?: string
  payment_method?: PaymentMethod
}) => api.post<GiftCard>('/admin/gift-cards', data).then(r => r.data)

/** `appointment_id` è facoltativo: al banco capita di scalare un buono senza
 *  un appuntamento a cui agganciarlo (un prodotto, o chi passa senza
 *  prenotare). Quando c'è, il riscatto ricorda su quale visita è stato speso. */
/** `appointment_id` è facoltativo: al banco capita di scalare un buono senza
 *  un appuntamento a cui agganciarlo (un prodotto, o chi passa senza
 *  prenotare). Quando c'è, il riscatto ricorda su quale visita è finito. */
export const redeemGiftCard = (id: number, data: {
  amount: number; appointment_id?: number; notes?: string
}) => api.post<GiftCard>(`/admin/gift-cards/${id}/redeem`, data).then(r => r.data)

export const cancelGiftCard = (id: number, data: {
  reason?: string; refund_amount?: number; refund_method?: 'contanti' | 'carta'
}) => api.post<GiftCard>(`/admin/gift-cards/${id}/cancel`, data).then(r => r.data)

export const reverseRedemption = (id: number, redemptionId: number, reason?: string) =>
  api.post<GiftCard>(
    `/admin/gift-cards/${id}/redemptions/${redemptionId}/reverse`, { reason },
  ).then(r => r.data)

/** Rimanda l'email. Con un indirizzo, lo corregge prima di spedire — è il
 *  motivo per cui di solito si rimanda. */
export const resendGiftCardEmail = (id: number, recipient_email?: string) =>
  api.post<GiftCard>(
    `/admin/gift-cards/${id}/resend-email`,
    recipient_email ? { recipient_email } : {},
  ).then(r => r.data)

export default api

// ── Registro messaggi (solo admin) ────────────────────────────────

export const getRegistroMessaggi = (params: {
  cerca?: string; dal?: string; al?: string; canale?: string
  tipo?: string; stato?: string; client_id?: number
  page?: number; page_size?: number
}) => api.get<PaginatedResponse<VoceRegistro>>('/admin/registro-messaggi', { params }).then(r => r.data)

export const getTipiMessaggio = () =>
  api.get<Record<string, string>>('/admin/registro-messaggi/tipi').then(r => r.data)
