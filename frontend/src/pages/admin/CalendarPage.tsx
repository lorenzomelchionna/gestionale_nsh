import React, { useState, useMemo, useCallback, useRef, useEffect } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import {
  format, addDays, startOfWeek, isSameDay, addMinutes, differenceInMinutes, startOfMonth,
  endOfMonth, isWithinInterval, startOfDay, endOfDay, toDate,
} from 'date-fns'
import { it } from 'date-fns/locale'
import {
  ChevronLeft, ChevronRight, ChevronDown, Plus, Check, X,
  Calendar as CalendarIcon, UserPlus, Euro, Banknote, CreditCard,
} from 'lucide-react'
import {
  getAppointmentsInRange, getCollaborators, confirmAppointment,
  rejectAppointment, completeAppointment, cancelAppointment, checkoutAppointment,
  createAppointment, getAllClients, getServices, updateAppointment, getAbsences, getChiusure,
  createClient, getAbsencesInRange, getExtraDaysInRange,
} from '@/services/api'
import {
  appuntamentiFra, assenzeFra, chiusureDaCopia, conRiserva, copre, straordinariFra,
} from '@/offline/agenda'
import { errorText } from '@/components/admin/ClientFormSheet'
import { motivoErrore, statoErrore, testoErrore } from '@/utils/errori'
import type { Absence, Appointment, ChiusuraSalone, Client, Collaborator, ExtraWorkDay } from '@/types'
import Sheet from '@/components/ui/Sheet'
import CalendarioMese from '@/components/ui/CalendarioMese'
import { EmptyState, Errore, NonCaricato, Segmented, SkeletonList } from '@/components/ui'
import { aggiornaAppuntamenti, aggiornaIncassi } from '@/utils/aggiorna'
import clsx from 'clsx'
import { serviceBlockStyle } from '@/utils/serviceColor'
import { useAuthStore } from '@/store/authStore'
import AvvisoCliente from '@/components/admin/AvvisoCliente'
import AvvisoNonArrivato, { SegnoNonArrivato } from '@/components/admin/AvvisoNonArrivato'
import ProdottiVenduti, { type RigaVendita, rigaValida, prezzoRiga, totaleProdotti } from '@/components/admin/ProdottiVenduti'
import { adesso, daMillisecondi, parseISO } from '@/utils/ora'

interface DragState {
  id: number
  durationMin: number
  collaboratorId: number
}

const SLOT_HEIGHT = 48  // px per 30-min slot
const HOUR_HEIGHT = SLOT_HEIGHT * 2
/** Apertura del salone: da qui parte di base la griglia. Un giorno
    straordinario che comincia prima (o un appuntamento che ci cade) la fa
    partire prima — vedi `startHour` in `CalendarPage`. */
const OPEN_HOUR = 8
/** Chiusura del salone: fin qui prenotano le clienti (il portale non va
    oltre, `CHIUSURA_PORTALE` nel backend) e fin qui arriva di base la griglia. */
const CLOSE_HOUR = 19
/** Dopo la chiusura il salone tiene ancora qualche cliente: la fascia fino
    alle 20 si prenota solo da qui, e nella griglia compare quando serve. */
const LATE_HOUR = 20

const minutiDelGiorno = (d: Date) => d.getHours() * 60 + d.getMinutes()

/** «07:30:00» → 450: gli orari dei giorni straordinari, ore di orologio. */
const minutiOrario = (orario: string) => Number(orario.slice(0, 2)) * 60 + Number(orario.slice(3, 5))

/**
 * Dove la colonna di un collaboratore è «fuori orario», in minuti dalla
 * mezzanotte: solo quello che uno straordinario cambia, e solo per chi ce
 * l'ha.
 *
 * Le righe in comune della griglia non si possono togliere — le colonne
 * devono restare allineate — quindi uno straordinario dalle 07:30 aggiunge
 * le 7 per tutti. Ma lavora solo chi ce l'ha: nelle colonne degli altri
 * quelle righe sono fuori orario, e nella sua lo è quello che sta fuori
 * dalle sue fasce, fino alla chiusura. Dopo le 19 resta la fascia del
 * salone, uguale per tutti (decisione del 2026-09-29).
 *
 * `straordinari` sono quelli del collaboratore per quel giorno. Senza, si
 * oscurano solo le righe prima delle 8: un giorno qualunque resta com'era.
 */
function fuoriOrario(straordinari: ExtraWorkDay[], startHour: number): [number, number][] {
  const inizioGriglia = startHour * 60
  const chiusura = CLOSE_HOUR * 60
  if (straordinari.length === 0) {
    return inizioGriglia < OPEN_HOUR * 60 ? [[inizioGriglia, OPEN_HOUR * 60]] : []
  }
  const fasce = straordinari
    .map(e => [minutiOrario(e.start_time), minutiOrario(e.end_time)] as [number, number])
    .sort((x, y) => x[0] - y[0])
  const fuori: [number, number][] = []
  let cursore = inizioGriglia
  for (const [da, a] of fasce) {
    if (da > cursore) fuori.push([cursore, Math.min(da, chiusura)])
    cursore = Math.max(cursore, a)
  }
  if (cursore < chiusura) fuori.push([cursore, chiusura])
  return fuori.filter(([da, a]) => a > da)
}

/** «Straordinario 07:30–20:00», come si legge in testata e nell'agenda. */
const extraDayLabel = (e: ExtraWorkDay) =>
  `Straordinario ${e.start_time.slice(0, 5)}–${e.end_time.slice(0, 5)}`

const TERMINAL_STATUSES = ['completed', 'cancelled', 'rejected']

const STATUS_LABELS: Record<string, string> = {
  pending:     'In attesa',
  confirmed:   'Confermato',
  rejected:    'Rifiutato',
  rescheduled: 'Riprogrammato',
  completed:   'Completato',
  cancelled:   'Annullato',
}

// Round date up to the next slot boundary (default 30 min).
function roundUpToSlot(d: Date, slotMin = 30): Date {
  const r = toDate(d)
  r.setSeconds(0, 0)
  const m = r.getMinutes()
  const remainder = m % slotMin
  if (remainder !== 0) r.setMinutes(m + (slotMin - remainder))
  return r
}

/**
 * Find the first free slot for a collaborator, starting from `from`.
 * Skips appointments in non-terminal status. Honors working hours.
 * If the candidate slot overlaps an existing appt, jumps to its end + round up.
 * Wraps to next day's OPEN_HOUR at closing time (CLOSE_HOUR): the
 * suggestion stays inside opening hours, the late band is chosen by hand.
 */
function computeFirstAvailableSlot(
  appointments: Appointment[],
  collaboratorId: number,
  from: Date,
  slotMin = 30,
): Date {
  const active = appointments
    .filter(a =>
      a.collaborator_id === collaboratorId &&
      !TERMINAL_STATUSES.includes(a.status)
    )
    .sort((a, b) => parseISO(a.start_time).getTime() - parseISO(b.start_time).getTime())

  let candidate = roundUpToSlot(from, slotMin)
  if (candidate.getHours() < OPEN_HOUR) {
    candidate.setHours(OPEN_HOUR, 0, 0, 0)
  }
  while (candidate.getHours() >= CLOSE_HOUR) {
    candidate = addDays(candidate, 1)
    candidate.setHours(OPEN_HOUR, 0, 0, 0)
  }

  // Push past any overlapping appointment
  let changed = true
  let safety = 50
  while (changed && safety-- > 0) {
    changed = false
    const slotEnd = addMinutes(candidate, slotMin)
    for (const a of active) {
      const aStart = parseISO(a.start_time)
      const aEnd = parseISO(a.end_time)
      // Overlap test
      if (candidate < aEnd && slotEnd > aStart) {
        candidate = roundUpToSlot(aEnd, slotMin)
        if (candidate.getHours() >= CLOSE_HOUR) {
          candidate = addDays(candidate, 1)
          candidate.setHours(OPEN_HOUR, 0, 0, 0)
        }
        changed = true
        break
      }
    }
  }
  return candidate
}

/**
 * Status is drawn, not coloured.
 *
 * The columns used to be washed in each collaborator's own hue, which brought
 * a second and third palette into a register that owns one. The block now
 * carries its state in its edge — filled for served, ruled for agreed,
 * pencilled dashed while a decision is pending, struck once it leaves the
 * book — and the collaborator is named in the band above the column instead.
 */
const APPT_BLOCK: Record<string, string> = {
  completed:   'bg-primary/10 border border-rule-soft border-l-2 border-l-primary text-foreground',
  confirmed:   'bg-field border border-border border-l-2 border-l-primary text-foreground',
  pending:     'bg-surface border border-dashed border-primary text-primary-dark',
  rescheduled: 'bg-band border border-border text-ink-2',
  cancelled:   'border border-border text-ink-3 line-through',
  rejected:    'border border-border text-ink-3 line-through',
}

const apptBlock = (status: string) => APPT_BLOCK[status] ?? APPT_BLOCK.confirmed

/** Il colore del servizio sopra la forma dello stato: tinta piena per quelli
    in agenda, sbiadita per annullati e rifiutati, che restano leggibili ma
    non devono sembrare lavoro da fare. */
const apptColor = (appt: Appointment) =>
  serviceBlockStyle(appt.service_colors, appt.status === 'cancelled' || appt.status === 'rejected')

/** I servizi come si leggono in agenda: «Taglio donna + Piega». */
const serviceLabel = (appt: Appointment) => (appt.service_names ?? []).join(' + ')

const LEGEND: { status: string; label: string }[] = [
  { status: 'completed', label: 'Completato' },
  { status: 'confirmed', label: 'Confermato' },
  { status: 'pending',   label: 'Da confermare' },
  { status: 'cancelled', label: 'Annullato' },
]

type ViewMode = 'day' | 'week'

/** The key to the grid: each state shown as the shape it actually takes. */
function StatusLegend() {
  return (
    <div className="hidden lg:flex items-center gap-5 flex-wrap">
      <span className="kicker">Stati</span>
      {LEGEND.map(({ status, label }) => (
        <span key={status} className="flex items-center gap-2">
          <span className={clsx('w-7 h-3 shrink-0', apptBlock(status))} aria-hidden="true" />
          <span className="text-[11px] text-ink-3">{label}</span>
        </span>
      ))}
    </div>
  )
}

/**
 * The current time, ruled across the column with a square dot on the gutter
 * side. Read at render: the grid already re-renders on every refetch, and a
 * dedicated timer would add a moving part for a line nobody reads to the minute.
 */
function NowRule({ date, timeToY, gridHeight }: {
  date: Date; timeToY: (d: Date) => number; gridHeight: number
}) {
  const now = adesso()
  if (!isSameDay(date, now)) return null
  const y = timeToY(now)
  if (y < 0 || y > gridHeight) return null
  return (
    <div
      className="absolute left-0 right-0 z-20 pointer-events-none"
      style={{ top: y }}
      aria-hidden="true"
    >
      <span className="block h-px bg-primary" />
      <span className="absolute left-0 -top-[2px] w-[5px] h-[5px] bg-primary" />
    </div>
  )
}

/**
 * L'orario `ore:minuti` nello stesso giorno di `giorno`, oppure `null` se non
 * è un orario. I campi sono `type="number"`: il browser lascia scrivere 24,
 * 75, -1 o 9.5, e da lì usciva una data non valida che faceva saltare
 * `toISOString()` invece di mostrare «Inserisci un orario valido».
 */
export function orarioNelGiorno(giorno: Date, ore: string, minuti: string): Date | null {
  if (!/^\d{1,2}$/.test(ore.trim()) || !/^\d{1,2}$/.test(minuti.trim())) return null
  const h = Number(ore), m = Number(minuti)
  if (h > 23 || m > 59) return null
  const risultato = toDate(giorno)
  risultato.setHours(h, m, 0, 0)
  return risultato
}

/**
 * Il titolo dell'agenda («mar 15 dicembre 2026») è anche il pulsante che apre
 * un mese da sfogliare: per prenotare a maggio non si deve premere › venti
 * volte. In vista settimana porta alla settimana del giorno scelto.
 */
function SaltaAData({ data, onScegli, chiuso, etichetta }: {
  data: Date
  onScegli: (d: Date) => void
  chiuso: (d: Date) => boolean
  etichetta: string
}) {
  const [aperto, setAperto] = useState(false)
  const box = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (!aperto) return
    const fuori = (e: MouseEvent | TouchEvent) => {
      if (box.current && !box.current.contains(e.target as Node)) setAperto(false)
    }
    const esc = (e: KeyboardEvent) => { if (e.key === 'Escape') setAperto(false) }
    document.addEventListener('mousedown', fuori)
    document.addEventListener('touchstart', fuori)
    document.addEventListener('keydown', esc)
    return () => {
      document.removeEventListener('mousedown', fuori)
      document.removeEventListener('touchstart', fuori)
      document.removeEventListener('keydown', esc)
    }
  }, [aperto])

  return (
    <div ref={box} className="relative min-w-0">
      <button
        type="button"
        onClick={() => setAperto(v => !v)}
        aria-expanded={aperto}
        aria-haspopup="dialog"
        title="Vai a una data"
        className="flex items-center gap-2 min-w-0 max-w-full px-1.5 py-1 rounded hover:bg-foreground/[0.05] transition-colors"
      >
        {/* first-letter, not `capitalize`: Italian month names stay lowercase. */}
        <h2 className="font-heading text-[19px] leading-tight tracking-[0.03em] text-foreground tabular-nums truncate first-letter:uppercase">
          {etichetta}
        </h2>
        <CalendarIcon className="w-4 h-4 shrink-0 text-muted-foreground" />
      </button>
      {aperto && (
        <div role="dialog" aria-label="Vai a una data" className="absolute right-0 lg:right-auto lg:left-0 top-full mt-2 z-40 w-72 max-w-[calc(100vw-2rem)] shadow-xl">
          <CalendarioMese
            scelto={data}
            chiuso={chiuso}
            onScegli={d => { onScegli(d); setAperto(false) }}
          />
        </div>
      )}
    </div>
  )
}

export default function CalendarPage() {
  const qc = useQueryClient()
  const [viewMode, setViewMode] = useState<ViewMode>('day')
  const [currentDate, setCurrentDate] = useState(adesso())
  const [selectedCollaboratorId, setSelectedCollaboratorId] = useState<number | null>(null)
  const [selectedAppointment, setSelectedAppointment] = useState<Appointment | null>(null)
  const [showCreateModal, setShowCreateModal] = useState(false)
  const [newApptSlot, setNewApptSlot] = useState<{ date: Date; collaboratorId: number } | null>(null)
  const [pendingMove, setPendingMove] = useState<{
    id: number; start: Date; end: Date; collaboratorId: number; originalCollaboratorId: number
  } | null>(null)
  const dragState = useRef<DragState | null>(null)
  const didDrag = useRef(false)

  // Date range for query
  const dateFrom = viewMode === 'day'
    ? format(currentDate, 'yyyy-MM-dd') + 'T00:00:00'
    : format(startOfWeek(currentDate, { weekStartsOn: 1 }), 'yyyy-MM-dd') + 'T00:00:00'
  const dateTo = viewMode === 'day'
    ? format(currentDate, 'yyyy-MM-dd') + 'T23:59:59'
    : format(addDays(startOfWeek(currentDate, { weekStartsOn: 1 }), 6), 'yyyy-MM-dd') + 'T23:59:59'

  const { data: apptsData, isError: apptsError, isLoading: apptsInArrivo } = useQuery({
    queryKey: ['appointments', dateFrom, dateTo, selectedCollaboratorId],
    networkMode: 'always',
    // Il calendario resta aperto tutto il giorno: senza, una prenotazione
    // dal portale o da un altro telefono non si vedeva finché non si toccava.
    refetchInterval: 60_000,
    // Senza rete, la copia salvata in questo browser (`offline/agenda.ts`),
    // purché copra almeno un capo dei giorni in vista.
    queryFn: () => conRiserva(
      'appuntamenti',
      () => getAppointmentsInRange({
        date_from: dateFrom,
        date_to: dateTo,
        collaborator_id: selectedCollaboratorId ?? undefined,
      }),
      c => copre(c, dateFrom.slice(0, 10)) || copre(c, dateTo.slice(0, 10))
        ? appuntamentiFra(c, dateFrom, dateTo, selectedCollaboratorId ?? undefined)
        : undefined,
    ),
  })

  const collabsQ = useQuery({
    queryKey: ['collaborators-active'],
    networkMode: 'always',
    queryFn: () => conRiserva(
      'collaboratori',
      () => getCollaborators({ active_only: true }),
      c => c.collaboratori && {
        items: c.collaboratori, total: c.collaboratori.length,
        page: 1, page_size: c.collaboratori.length, pages: 1,
      },
    ),
  })

  const collabsData = collabsQ.data

  // Giorni di chiusura, per tutto lo staff. Fino al 2026-12-07 si leggevano
  // dalla configurazione intera, che è da admin: il collaboratore ripiegava
  // sui default (domenica e lunedì, niente ferie né festivi) e poteva
  // prenotare a salone chiuso.
  const chiusureQ = useQuery({
    queryKey: ['chiusure'],
    networkMode: 'always',
    queryFn: () => conRiserva('chiusure', getChiusure, chiusureDaCopia),
  })

  const chiusure = chiusureQ.data

  // Cancelled/rejected appointments free up their slot: hide them so the
  // calendar slot becomes clickable again for a new booking.
  const appointments = (apptsData?.items ?? []).filter(
    a => a.status !== 'cancelled' && a.status !== 'rejected'
  )
  const collaborators = collabsData?.items ?? []
  // Chi è stato disattivato ma ha ancora appuntamenti nei giorni in vista:
  // senza la sua colonna quelle clienti non si vedrebbero da nessuna parte.
  const conInattivi = collabsData
    ? [...collaborators, ...nonPiuAttivi(appointments, collaborators)]
    : collaborators
  const visibleCollabs = selectedCollaboratorId
    ? conInattivi.filter(c => c.id === selectedCollaboratorId)
    : conInattivi

  // Assenze e permessi dei giorni in vista. Prima la griglia non li chiedeva:
  // un permesso bloccava le prenotazioni online ma qui l'ora sembrava libera.
  const assenzeQ = useQuery({
    queryKey: ['absences-range', dateFrom.slice(0, 10), dateTo.slice(0, 10)],
    networkMode: 'always',
    queryFn: () => conRiserva(
      'assenze',
      () => getAbsencesInRange(dateFrom.slice(0, 10), dateTo.slice(0, 10)),
      c => assenzeFra(c, dateFrom.slice(0, 10), dateTo.slice(0, 10)),
    ),
  })
  const visibleIds = new Set(visibleCollabs.map(c => c.id))
  const absences = (assenzeQ.data ?? []).filter(a => visibleIds.has(a.collaborator_id))

  // I giorni straordinari in vista. Fino al 2026-10-06 la griglia non li
  // chiedeva: un sabato dalle 07:30 valeva per il portale, che le 07:30 le
  // offriva, ma qui la griglia partiva comunque alle 8 — l'ora non si vedeva
  // e non si poteva prenotare, e una cliente presa online alle 07:30 sarebbe
  // finita sopra il bordo, invisibile.
  const extraQ = useQuery({
    queryKey: ['extra-days-range', dateFrom.slice(0, 10), dateTo.slice(0, 10)],
    networkMode: 'always',
    queryFn: () => conRiserva(
      'straordinari',
      () => getExtraDaysInRange(dateFrom.slice(0, 10), dateTo.slice(0, 10)),
      c => straordinariFra(c, dateFrom.slice(0, 10), dateTo.slice(0, 10)),
    ),
  })
  const extraDays = (extraQ.data ?? []).filter(e => visibleIds.has(e.collaborator_id))

  // La griglia va dall'apertura alla chiusura, e si allarga quanto serve a
  // non nascondere niente: prima delle 8 se un giorno straordinario o un
  // appuntamento comincia prima, dopo le 19 se qualcosa finisce dopo. La
  // fascia dopo la chiusura si apre anche a mano, per prenotarci.
  const primoInizio = Math.min(
    OPEN_HOUR * 60,
    ...extraDays.map(e => minutiOrario(e.start_time)),
    ...appointments.map(a => minutiDelGiorno(parseISO(a.start_time))),
  )
  const ultimaFine = Math.max(
    CLOSE_HOUR * 60,
    ...extraDays.map(e => minutiOrario(e.end_time)),
    ...appointments.map(a => minutiDelGiorno(parseISO(a.end_time))),
  )
  const startHour = Math.floor(primoInizio / 60)
  const [lateOpen, setLateOpen] = useState(false)
  const hasLate = ultimaFine > CLOSE_HOUR * 60
  const endHour = lateOpen || hasLate ? Math.max(LATE_HOUR, Math.ceil(ultimaFine / 60)) : CLOSE_HOUR
  const gridHeight = (endHour - startHour) * HOUR_HEIGHT

  // Mutations
  const invalidate = () => { void aggiornaAppuntamenti(qc) }

  const isAdmin = useAuthStore(s => s.user?.role === 'admin')
  const moveMut = useMutation({
    mutationFn: ({ id, start_time, end_time, collaborator_id, forza, sopra }: {
      id: number; start_time: string; end_time: string; collaborator_id: number
      forza: boolean; sopra: boolean
    }) => updateAppointment(
      id, { start_time, end_time, collaborator_id }, { forzaChiusura: forza, controlla: !sopra },
    ),
    onSuccess: invalidate,
  })
  // Due 409 diversi. Sopra un'altra cliente può insistere chiunque; a salone
  // chiuso solo un admin.
  const moveSopra = moveMut.isError && motivoErrore(moveMut.error) === 'sovrapposizione'
  const moveChiuso = moveMut.isError && !moveSopra && statoErrore(moveMut.error) === 409

  const attivi = useMemo(() => new Set(collabsData?.items.map(c => c.id)), [collabsData])

  const handleDrop = useCallback((dropDate: Date, collaboratorId: number, relativeY: number) => {
    const ds = dragState.current
    if (!ds) return
    // A chi non lavora più qui non si dà niente di nuovo.
    if (collaboratorId !== ds.collaboratorId && !attivi.has(collaboratorId)) return
    const snappedMin = Math.floor(relativeY / SLOT_HEIGHT) * 30
    const clampedMin = Math.max(0, Math.min(snappedMin, (endHour - startHour) * 60 - ds.durationMin))
    const start = toDate(dropDate)
    start.setHours(startHour + Math.floor(clampedMin / 60), clampedMin % 60, 0, 0)
    const end = addMinutes(start, ds.durationMin)
    setPendingMove({ id: ds.id, start, end, collaboratorId, originalCollaboratorId: ds.collaboratorId })
    dragState.current = null
  }, [endHour, startHour, attivi])

  // Drop on top of another appointment → start exactly at its end (no snap)
  const handleDropOnAppointment = useCallback((targetAppt: Appointment) => {
    const ds = dragState.current
    if (!ds || ds.id === targetAppt.id) return
    if (targetAppt.collaborator_id !== ds.collaboratorId && !attivi.has(targetAppt.collaborator_id)) return
    const start = parseISO(targetAppt.end_time)
    const end = addMinutes(start, ds.durationMin)
    setPendingMove({
      id: ds.id,
      start,
      end,
      collaboratorId: targetAppt.collaborator_id,
      originalCollaboratorId: ds.collaboratorId,
    })
    dragState.current = null
  }, [attivi])

  // Le cinque operazioni della finestra di un appuntamento. La finestra si
  // chiude quando il server ha detto sì, non quando si preme: prima un
  // rifiuto passava in silenzio, e la nota appena scritta andava persa.
  const fatto = (id: number) => {
    invalidate()
    setSelectedAppointment(a => (a?.id === id ? null : a))
  }
  const confirmMut = useMutation({
    mutationFn: confirmAppointment,
    onSuccess: (_, id) => fatto(id),
  })
  const rejectMut = useMutation({
    mutationFn: ({ id, reason }: { id: number; reason?: string }) => rejectAppointment(id, reason),
    onSuccess: (_, { id }) => fatto(id),
  })
  const completeMut = useMutation({
    mutationFn: ({ id, visitNotes }: { id: number; visitNotes?: string }) =>
      completeAppointment(id, visitNotes),
    onSuccess: (_, { id }) => fatto(id),
  })
  // Incassa: chiude la visita e registra il pagamento. Oltre al calendario
  // cambiano la Cassa e il cruscotto, che leggono i pagamenti.
  const checkoutMut = useMutation({
    mutationFn: ({ id, ...data }: { id: number } & Parameters<typeof checkoutAppointment>[1]) =>
      checkoutAppointment(id, data),
    onSuccess: (_, { id }) => {
      // La giacenza dei prodotti venduti è cambiata.
      qc.invalidateQueries({ queryKey: ['products'] })
      void aggiornaIncassi(qc)
      fatto(id)
    },
  })
  const cancelMut = useMutation({
    mutationFn: ({ id, reason }: { id: number; reason?: string }) => cancelAppointment(id, reason),
    onSuccess: (_, { id }) => fatto(id),
  })
  const operazioni = [confirmMut, rejectMut, completeMut, checkoutMut, cancelMut]
  const operazioneInCorso = operazioni.some(m => m.isPending)
  const operazioneFallita = operazioni.find(m => m.isError)
  const dimenticaErrori = () => operazioni.forEach(m => m.reset())
  const apri = (a: Appointment) => { dimenticaErrori(); setSelectedAppointment(a) }

  // Chiusure del salone, solo per segnarle nel salto a una data: lì i giorni
  // chiusi restano apribili, per vedere cosa c'era.
  const giornoChiuso = (d: Date) => {
    const iso = format(d, 'yyyy-MM-dd')
    return (chiusure?.closed_weekdays ?? [0, 1]).includes(d.getDay()) ||
      (chiusure?.closed_dates ?? []).some(c => c.dal <= iso && iso <= c.al)
  }

  // Navigation
  const navigate = (dir: 1 | -1) => {
    setCurrentDate(d => viewMode === 'day' ? addDays(d, dir) : addDays(d, dir * 7))
  }

  // Time → Y position
  const timeToY = (dt: Date) => {
    const totalMin = dt.getHours() * 60 + dt.getMinutes() - startHour * 60
    return (totalMin / 30) * SLOT_HEIGHT
  }

  // Duration → height
  const durationToH = (start: Date, end: Date) => {
    const mins = differenceInMinutes(end, start)
    return (mins / 30) * SLOT_HEIGHT
  }

  // La domenica si mostra quando c'è qualcosa da vedere: un'apertura
  // straordinaria, un appuntamento, o un salone che la domenica lavora.
  const lunedi = startOfWeek(currentDate, { weekStartsOn: 1 })
  const domenica = addDays(lunedi, 6)
  const domenicaInVista = !(chiusure?.closed_weekdays ?? [0, 1]).includes(0)
    || extraDays.some(e => e.date === format(domenica, 'yyyy-MM-dd'))
    || appointments.some(a => isSameDay(parseISO(a.start_time), domenica))

  const days = viewMode === 'day'
    ? [currentDate]
    : Array.from({ length: domenicaInVista ? 7 : 6 }, (_, i) => addDays(lunedi, i))

  // Click on empty slot
  const handleSlotClick = (date: Date, collaboratorId: number) => {
    setNewApptSlot({ date, collaboratorId })
    setShowCreateModal(true)
  }

  const openCreate = () => {
    const collabId = selectedCollaboratorId ?? collaborators[0]?.id
    if (collabId) {
      // Dal giorno in vista, se è più avanti di oggi: chi è andato a maggio
      // per prenotare a maggio non deve ritrovarsi il modulo su oggi.
      const ora = adesso()
      const inVista = startOfDay(days[0])
      const da = inVista > ora ? inVista : ora
      const firstSlot = computeFirstAvailableSlot(appointments, collabId, da)
      setNewApptSlot({ date: firstSlot, collaboratorId: collabId })
    }
    setShowCreateModal(true)
  }

  return (
    <div className="flex flex-col h-full gap-3 lg:gap-4">
      {/* Toolbar — stacks into rows on phones so nothing is pushed off-screen. */}
      {/* Su un desktop stretto la data andava a zero caratteri, schiacciata dai
          controlli a destra: con flex-wrap i controlli scendono sotto. */}
      <div className="flex flex-col gap-3 lg:flex-row lg:flex-wrap lg:items-center lg:justify-between">
        <div className="flex items-center gap-3 min-w-0 lg:flex-1 lg:min-w-[22rem]">
          {/* One bordered unit rather than three loose buttons: stepping a day
              and returning to today are the same control. */}
          <div className="flex items-stretch h-10 border border-border shrink-0">
            <button
              onClick={() => navigate(-1)}
              className="w-9 flex items-center justify-center text-muted-foreground hover:bg-foreground/[0.05] hover:text-foreground transition-colors"
              aria-label="Precedente"
            >
              <ChevronLeft className="w-4 h-4" />
            </button>
            <button
              onClick={() => setCurrentDate(adesso())}
              className="px-3.5 border-x border-border font-heading text-[11px] uppercase tracking-[0.12em] text-muted-foreground hover:bg-foreground/[0.05] hover:text-foreground transition-colors"
            >
              Oggi
            </button>
            <button
              onClick={() => navigate(1)}
              className="w-9 flex items-center justify-center text-muted-foreground hover:bg-foreground/[0.05] hover:text-foreground transition-colors"
              aria-label="Successivo"
            >
              <ChevronRight className="w-4 h-4" />
            </button>
          </div>
          <SaltaAData
            data={currentDate}
            onScegli={setCurrentDate}
            chiuso={giornoChiuso}
            etichetta={viewMode === 'day'
              ? format(currentDate, 'EEE d MMMM yyyy', { locale: it })
              : `${format(days[0], 'd MMM', { locale: it })} – ${format(days[days.length - 1], 'd MMM yyyy', { locale: it })}`
            }
          />
        </div>

        <div className="flex items-center gap-2 shrink-0">
          {/* Day/week toggle is desktop-only: the mobile agenda is always
              a single day, and a week of columns is unreadable at 375px. */}
          <Segmented
            className="hidden lg:flex"
            value={viewMode}
            onChange={setViewMode}
            options={[
              { value: 'day', label: 'Giorno' },
              { value: 'week', label: 'Settimana' },
            ]}
          />

          {/* La fascia dopo la chiusura, per prenotarci dal salone. Resta
              aperta da sola se dentro c'è già un appuntamento. */}
          <div className="segmented hidden lg:flex">
            <button
              type="button"
              onClick={() => setLateOpen(v => !v)}
              disabled={hasLate}
              aria-pressed={endHour === LATE_HOUR}
              className={clsx('segmented-item', endHour === LATE_HOUR && 'segmented-item-active')}
              title={hasLate
                ? "Nei giorni in vista c'è un appuntamento o un giorno straordinario dopo le 19: la fascia resta visibile"
                : 'Mostra la fascia 19–20, prenotabile solo dal salone'}
            >
              Dopo le 19
            </button>
          </div>

          <select
            className="input !min-h-[2.5rem] h-10 text-[13px] py-1.5 flex-1 lg:flex-none lg:w-48"
            value={selectedCollaboratorId ?? ''}
            onChange={e => setSelectedCollaboratorId(e.target.value ? Number(e.target.value) : null)}
            aria-label="Filtra per collaboratore"
          >
            <option value="">Tutti i collaboratori</option>
            {collaborators.map(c => (
              <option key={c.id} value={c.id}>{c.first_name} {c.last_name}</option>
            ))}
          </select>

          <button onClick={openCreate} className="btn-primary btn-sm shrink-0">
            <Plus className="w-4 h-4" />
            <span className="hidden sm:inline">Nuovo</span>
          </button>
        </div>
      </div>

      <StatusLegend />

      {/* Una griglia vuota direbbe «nessun appuntamento». Se i giorni in vista
          non sono arrivati (senza rete e fuori dall'agenda salvata, o il
          server che risponde con un errore), va detto. */}
      {apptsError && (
        <p role="alert" className="border border-danger bg-danger/[0.08] px-4 py-2.5 text-[13px] text-foreground">
          Non riesco a caricare gli appuntamenti di questi giorni. La griglia qui sotto
          <strong> non è vuota davvero</strong>: senza internet si vedono solo i giorni
          dell'agenda salvata.
        </p>
      )}

      {/* Le ore di chi è assente sembrerebbero libere. */}
      {!apptsError && [collabsQ, chiusureQ, assenzeQ, extraQ].some(q => q.isError && !q.data) && (
        <div className="border border-danger bg-danger/[0.08] px-4 py-2.5">
          <NonCaricato
            compatto
            titolo="Mancano colonne, assenze o chiusure: un'ora che sembra libera può non esserlo"
            query={{
              error: [collabsQ, chiusureQ, assenzeQ, extraQ].find(q => q.isError)?.error,
              isFetching: [collabsQ, chiusureQ, assenzeQ, extraQ].some(q => q.isFetching),
              refetch: () => [collabsQ, chiusureQ, assenzeQ, extraQ].forEach(q => { if (q.isError) void q.refetch() }),
            }}
          />
        </div>
      )}

      {/* Mobile: chronological agenda instead of a squeezed time grid. */}
      <AgendaView
        date={currentDate}
        appointments={appointments}
        absences={absences}
        extraDays={extraDays}
        collaborators={visibleCollabs}
        inArrivo={apptsInArrivo}
        nonArrivati={apptsError}
        onAppointmentClick={apri}
        onCreate={openCreate}
      />

      {/* Desktop: full time grid with drag & drop. */}
      <div className="card flex-1 overflow-auto hidden lg:block">
        <div className="flex pb-2">
          {/* Time gutter — the band runs across it so the header reads as one strip. */}
          <div className="w-14 flex-shrink-0">
            <div className="h-14 band" /> {/* header spacer */}
            {/* Ogni mezz'ora ha la sua etichetta, più piccola di quella
                dell'ora; l'ultima è il bordo della griglia, cioè la chiusura
                (o le 20 con la fascia aperta). */}
            <div className="relative" style={{ height: gridHeight }}>
              {Array.from({ length: (endHour - startHour) * 2 + 1 }, (_, i) => {
                const mezza = i % 2 === 1
                return (
                  <div
                    key={i}
                    className={clsx(
                      'absolute right-2 tabular-nums -translate-y-1/2 leading-none',
                      mezza ? 'text-[10.5px] text-ink-3/80' : 'text-[12px] text-ink-2',
                    )}
                    style={{ top: i * SLOT_HEIGHT }}
                  >
                    {String(startHour + Math.floor(i / 2)).padStart(2, '0')}:{mezza ? '30' : '00'}
                  </div>
                )
              })}
            </div>
          </div>

          {/* Day columns */}
          {viewMode === 'day' ? (
            // Day view: one column per collaborator
            <div className="flex flex-1 min-w-0">
              {visibleCollabs.map(collab => (
                <DayColumn
                  key={collab.id}
                  collaborator={collab}
                  date={currentDate}
                  appointments={appointments.filter(a => a.collaborator_id === collab.id)}
                  absences={absences.filter(a => a.collaborator_id === collab.id)}
                  extraDays={extraDays.filter(e => e.collaborator_id === collab.id)}
                  startHour={startHour}
                  gridHeight={gridHeight}
                  timeToY={timeToY}
                  durationToH={durationToH}
                  onSlotClick={(d) => { if (attivi.has(collab.id)) handleSlotClick(d, collab.id) }}
                  onAppointmentClick={(a) => { if (!didDrag.current) apri(a) }}
                  dragState={dragState}
                  didDrag={didDrag}
                  onDrop={(relY) => handleDrop(currentDate, collab.id, relY)}
                  onDropOnAppointment={handleDropOnAppointment}
                />
              ))}
            </div>
          ) : (
            // Week view: one column per day
            <div className="flex flex-1 min-w-0">
              {days.map(day => (
                <WeekDayColumn
                  key={day.toISOString()}
                  date={day}
                  collaborators={visibleCollabs}
                  appointments={appointments.filter(a => isSameDay(parseISO(a.start_time), day))}
                  absences={absences}
                  extraDays={extraDays}
                  startHour={startHour}
                  gridHeight={gridHeight}
                  timeToY={timeToY}
                  durationToH={durationToH}
                  onSlotClick={(d) => handleSlotClick(d, visibleCollabs[0]?.id ?? 0)}
                  onAppointmentClick={(a) => { if (!didDrag.current) apri(a) }}
                  dragState={dragState}
                  didDrag={didDrag}
                  onDrop={(relY, collaboratorId) => handleDrop(day, collaboratorId, relY)}
                  onDropOnAppointment={handleDropOnAppointment}
                />
              ))}
            </div>
          )}
        </div>
      </div>

      {/* Appointment detail modal */}
      {selectedAppointment && (
        <AppointmentModal
          appointment={selectedAppointment}
          appointments={appointments}
          // A metà di un'operazione resta aperta: chiudendola, un rifiuto del
          // server non avrebbe più dove comparire.
          onClose={() => { if (!operazioneInCorso) setSelectedAppointment(null) }}
          inCorso={operazioneInCorso}
          errore={operazioneFallita
            ? testoErrore(operazioneFallita.error, 'Operazione non riuscita. Riprova.') : ''}
          onConfirm={() => { dimenticaErrori(); confirmMut.mutate(selectedAppointment.id) }}
          onReject={(reason) => { dimenticaErrori(); rejectMut.mutate({ id: selectedAppointment.id, reason }) }}
          onComplete={(visitNotes) => { dimenticaErrori(); completeMut.mutate({ id: selectedAppointment.id, visitNotes }) }}
          onCheckout={(data) => { dimenticaErrori(); checkoutMut.mutate({ id: selectedAppointment.id, ...data }) }}
          onCancel={(reason) => { dimenticaErrori(); cancelMut.mutate({ id: selectedAppointment.id, reason }) }}
          onInvalidate={invalidate}
        />
      )}

      {/* Create modal */}
      {showCreateModal && (
        <CreateAppointmentModal
          initialSlot={newApptSlot}
          collaborators={collaborators}
          closedWeekdays={chiusure?.closed_weekdays ?? [0, 1]}
          closedDates={chiusure?.closed_dates ?? []}
          onClose={() => { setShowCreateModal(false); setNewApptSlot(null) }}
          onCreated={() => { invalidate(); setShowCreateModal(false); setNewApptSlot(null) }}
        />
      )}

      {/* Move confirmation modal */}
      {pendingMove && (() => {
        const fromCollab = conInattivi.find(c => c.id === pendingMove.originalCollaboratorId)
        const toCollab = conInattivi.find(c => c.id === pendingMove.collaboratorId)
        const spostato = appointments.find(a => a.id === pendingMove.id)
        const orarioCambiato = !!spostato && parseISO(spostato.start_time).getTime() !== pendingMove.start.getTime()
        const collabChanged = pendingMove.collaboratorId !== pendingMove.originalCollaboratorId
        return (
          <Sheet
            onClose={() => { setPendingMove(null); moveMut.reset() }}
            title="Sposta appuntamento"
            size="sm"
            footer={
              <>
                <button className="btn-secondary btn-sm" onClick={() => { setPendingMove(null); moveMut.reset() }}>
                  Annulla
                </button>
                {!(moveChiuso && !isAdmin) && (
                  <button
                    className="btn-primary btn-sm"
                    disabled={moveMut.isPending}
                    onClick={() => {
                      moveMut.mutate({
                        id: pendingMove.id,
                        start_time: pendingMove.start.toISOString(),
                        end_time: pendingMove.end.toISOString(),
                        collaborator_id: pendingMove.collaboratorId,
                        // Un sì già dato resta, se il server ha poi un'altra
                        // obiezione: sono due domande in fila.
                        forza: isAdmin && (moveChiuso || (moveMut.isError && !!moveMut.variables?.forza)),
                        sopra: moveSopra || (moveMut.isError && !!moveMut.variables?.sopra),
                      }, { onSuccess: () => setPendingMove(null) })
                    }}
                  >
                    {moveMut.isPending ? 'Salvataggio...' : moveChiuso || moveSopra ? 'Sposta comunque' : 'Conferma'}
                  </button>
                )}
              </>
            }
          >
            <div className="text-sm text-muted-foreground space-y-2">
              <p>
                Nuovo orario:{' '}
                <span className="font-medium text-foreground">
                  {format(pendingMove.start, 'dd/MM/yyyy HH:mm')} → {format(pendingMove.end, 'HH:mm')}
                </span>
              </p>
              {collabChanged && (
                <p>
                  Collaboratore:{' '}
                  <span className="font-medium text-foreground">
                    {fromCollab?.first_name ?? '–'} → {toCollab?.first_name ?? '–'}
                  </span>
                </p>
              )}
              {spostato && orarioCambiato && pendingMove.start > adesso() && (
                <AvvisoCliente appuntamento={spostato} sposta />
              )}
              {moveMut.isError && (
                <p className="text-danger">
                  {errorText(moveMut.error)}
                  {moveChiuso && isAdmin && ' Come admin puoi spostarlo comunque.'}
                  {moveSopra && ' Vuoi spostarlo comunque?'}
                </p>
              )}
            </div>
          </Sheet>
        )
      })()}
    </div>
  )
}

/** Le persone non più attive a cui appartiene almeno uno di questi
    appuntamenti. Il nome viene dall'appuntamento: c'è anche nella copia per
    quando manca internet. */
function nonPiuAttivi(appuntamenti: Appointment[], attivi: Collaborator[]): Collaborator[] {
  const visti = new Set(attivi.map(c => c.id))
  return appuntamenti.flatMap(a => {
    if (visti.has(a.collaborator_id)) return []
    visti.add(a.collaborator_id)
    return [{
      id: a.collaborator_id, first_name: a.collaborator_name || 'Senza nome', last_name: 'non in servizio',
      phone: null, email: null, photo_url: null, is_active: false, visible_online: false,
      color: '#999999', created_at: '', schedules: [], service_ids: [],
    }]
  })
}

/** Il clic che il browser può mandare subito dopo il rilascio non è un clic.
    Dura un attimo: prima restava «appena trascinato» finché non si cliccava
    qualcosa, e quel primo clic andava perso. */
function appenaTrascinato(didDrag: React.MutableRefObject<boolean>) {
  didDrag.current = true
  window.setTimeout(() => { didDrag.current = false }, 100)
}

// ── Day column ────────────────────────────────────────────────────

function DayColumn({ collaborator, date, appointments, absences, extraDays, startHour, gridHeight, timeToY, durationToH, onSlotClick, onAppointmentClick, dragState, didDrag, onDrop, onDropOnAppointment }: {
  collaborator: Collaborator
  date: Date
  appointments: Appointment[]
  absences: Absence[]
  extraDays: ExtraWorkDay[]
  startHour: number
  gridHeight: number
  timeToY: (d: Date) => number
  durationToH: (s: Date, e: Date) => number
  onSlotClick: (d: Date) => void
  onAppointmentClick: (a: Appointment) => void
  dragState: React.MutableRefObject<DragState | null>
  didDrag: React.MutableRefObject<boolean>
  onDrop: (relativeY: number) => void
  onDropOnAppointment: (target: Appointment) => void
}) {
  const fullDayAbsence = absencesOn(absences, date).find(isFullDay)
  const suoiStraordinari = extraDays.filter(e => e.date === format(date, 'yyyy-MM-dd'))
  const straordinario = suoiStraordinari[0]
  return (
    <div className="flex-1 min-w-[120px] border-l border-rule">
      {/* Header — the band names the column; the rules separate it. */}
      <div className="h-14 band px-2.5 flex flex-col justify-center overflow-hidden">
        <span className="font-heading text-[15px] leading-tight tracking-[0.03em] text-foreground truncate">
          {collaborator.first_name}
        </span>
        {/* Una giornata intera d'assenza si dice qui, nella testata che resta
            in vista: l'etichetta sul tratteggio sparisce appena si scorre. */}
        {fullDayAbsence ? (
          <span className="text-[11px] leading-tight text-ink-2 font-medium truncate">
            {absenceLabel(fullDayAbsence)}
          </span>
        ) : straordinario ? (
          // Che l'orario di quel giorno è diverso dal solito si dice qui: è
          // la prova, per chi lo ha impostato, che il calendario lo sa.
          <span className="text-[11px] leading-tight text-primary-dark font-medium truncate">
            {extraDayLabel(straordinario)}
          </span>
        ) : (
          <span className="text-[11px] leading-tight text-ink-3 truncate">
            {collaborator.last_name}
          </span>
        )}
      </div>
      {/* Grid */}
      <div
        className="relative"
        style={{ height: gridHeight }}
        onClick={(e) => {
          if (didDrag.current) return
          const rect = (e.currentTarget as HTMLElement).getBoundingClientRect()
          const y = e.clientY - rect.top
          const totalMin = (y / SLOT_HEIGHT) * 30
          const slotMin = Math.floor(totalMin / 30) * 30
          const slotDate = toDate(date)
          slotDate.setHours(startHour + Math.floor(slotMin / 60), slotMin % 60, 0, 0)
          onSlotClick(slotDate)
        }}
        onDragOver={(e) => { e.preventDefault(); e.dataTransfer.dropEffect = 'move' }}
        onDrop={(e) => {
          e.preventDefault()
          const rect = (e.currentTarget as HTMLElement).getBoundingClientRect()
          onDrop(e.clientY - rect.top)
          appenaTrascinato(didDrag)
        }}
      >
        {/* Hour lines — full rule on the hour, soft one on the half. */}
        {Array.from({ length: gridHeight / SLOT_HEIGHT }, (_, i) => (
          <div
            key={i}
            className={clsx('absolute left-0 right-0 border-t', i % 2 === 0 ? 'border-rule' : 'border-rule-soft')}
            style={{ top: i * SLOT_HEIGHT }}
          />
        ))}
        <AfterClosingBand startHour={startHour} gridHeight={gridHeight} />
        {fuoriOrario(suoiStraordinari, startHour).map(([da, a]) => (
          <OffHoursBlock key={da} da={da} a={a} startHour={startHour} />
        ))}
        <NowRule date={date} timeToY={timeToY} gridHeight={gridHeight} />
        {absencesOn(absences, date).map(a => (
          <AbsenceBlock key={a.id} absence={a} date={date} gridHeight={gridHeight} timeToY={timeToY} />
        ))}
        {/* Appointments */}
        {appointments.map(appt => {
          const start = parseISO(appt.start_time)
          const end = parseISO(appt.end_time)
          const top = timeToY(start)
          const height = Math.max(durationToH(start, end), 20)
          return (
            <div
              key={appt.id}
              draggable
              className={clsx(
                'absolute left-1 right-1 px-2 py-1 overflow-hidden z-10',
                'cursor-grab active:cursor-grabbing hover:border-primary transition-colors',
                apptBlock(appt.status)
              )}
              style={{ top, height, ...apptColor(appt) }}
              title={[appt.client_name, serviceLabel(appt)].filter(Boolean).join(' · ')}
              onDragStart={() => {
                didDrag.current = false
                dragState.current = {
                  id: appt.id,
                  durationMin: differenceInMinutes(end, start),
                  collaboratorId: appt.collaborator_id,
                }
              }}
              onDragOver={(e) => { e.preventDefault(); e.stopPropagation(); e.dataTransfer.dropEffect = 'move' }}
              onDrop={(e) => { e.preventDefault(); e.stopPropagation(); onDropOnAppointment(appt); appenaTrascinato(didDrag) }}
              onClick={(e) => { e.stopPropagation(); onAppointmentClick(appt) }}
            >
              <p className="font-heading text-[16px] leading-tight tracking-[0.02em] truncate">
                <SegnoNonArrivato appuntamento={appt} />{appt.client_name}
              </p>
              {/* Orario e servizio sulla stessa riga: un appuntamento di mezz'ora
                  è alto 48 px, e una terza riga non ci starebbe. */}
              <p className="text-[13px] leading-tight truncate text-ink-2 mt-0.5">
                <span className="tabular-nums">{format(start, 'HH:mm')}</span>
                {serviceLabel(appt) && <span> · {serviceLabel(appt)}</span>}
              </p>
            </div>
          )
        })}
      </div>
    </div>
  )
}

// ── After closing ─────────────────────────────────────────────────

/**
 * L'ora dopo la chiusura, quando la griglia la mostra. Una tinta piatta, non
 * il tratteggio delle assenze: lì non si lavora, qui sì, ma solo su
 * prenotazione del salone. Non intercetta i clic, così un clic nella fascia
 * apre «nuovo appuntamento» come ovunque.
 */
function AfterClosingBand({ startHour, gridHeight }: { startHour: number; gridHeight: number }) {
  const top = (CLOSE_HOUR - startHour) * HOUR_HEIGHT
  if (gridHeight <= top) return null
  return (
    <div
      className="absolute left-0 right-0 bottom-0 bg-ink-3/[0.12] border-t-2 border-ink-3/50 pointer-events-none"
      style={{ top }}
      aria-hidden="true"
    >
      {/* A capo invece che troncata: nella settimana la colonna è stretta. */}
      <span className="block px-1.5 pt-0.5 text-[11px] leading-tight italic text-ink-3 break-words">
        Oltre chiusura
      </span>
    </div>
  )
}

/**
 * Un tratto di colonna fuori orario. Tinta piatta come la fascia dopo la
 * chiusura, ma senza filo in cima e senza clic: lì il salone prenota, qui
 * nessuno lavora. Prenotare comunque si può dal pulsante «Nuovo», non per
 * sbaglio dalla griglia.
 */
function OffHoursBlock({ da, a, startHour }: { da: number; a: number; startHour: number }) {
  const top = ((da - startHour * 60) / 30) * SLOT_HEIGHT
  const height = ((a - da) / 30) * SLOT_HEIGHT
  return (
    <div
      className="absolute left-0 right-0 z-[4] bg-ink-3/[0.12] cursor-not-allowed"
      style={{ top, height }}
      title="Fuori orario"
      onClick={e => e.stopPropagation()}
    >
      {height >= 24 && (
        <span className="block px-1.5 pt-0.5 text-[11px] leading-tight italic text-ink-3 truncate">
          Fuori orario
        </span>
      )}
    </div>
  )
}

// ── Absences ──────────────────────────────────────────────────────

const ABSENCE_TYPE_LABEL: Record<string, string> = {
  ferie: 'Ferie', permesso: 'Permesso', malattia: 'Malattia', altro: 'Assenza',
}

/** Il tratteggio che dice «qui non si lavora»: nessuna tinta, niente bordo
    pieno, niente che somigli a un appuntamento. */
const ABSENCE_STRIPES: React.CSSProperties = {
  backgroundImage:
    'repeating-linear-gradient(135deg, hsl(var(--ink-3) / 0.22) 0 6px, transparent 6px 12px)',
}

const isFullDay = (a: Absence) => a.start_time == null || a.end_time == null

/** Le assenze che valgono in quel giorno. Un permesso su più giorni vale
    quella fascia in ciascuno, come per le prenotazioni online. */
function absencesOn(absences: Absence[], day: Date): Absence[] {
  const d = format(day, 'yyyy-MM-dd')
  return absences
    .filter(a => a.start_date <= d && d <= a.end_date)
    .sort((x, y) => Number(!isFullDay(x)) - Number(!isFullDay(y)) || (x.start_time ?? '').localeCompare(y.start_time ?? ''))
}

function absenceLabel(a: Absence): string {
  const tipo = ABSENCE_TYPE_LABEL[a.type] ?? 'Assenza'
  const quando = isFullDay(a)
    ? 'tutto il giorno'
    : `${a.start_time!.slice(0, 5)}–${a.end_time!.slice(0, 5)}`
  return [`${tipo} ${quando}`, a.notes?.trim()].filter(Boolean).join(' · ')
}

/**
 * Un'assenza nella griglia. Sotto gli appuntamenti (z-5 contro z-10): se
 * qualcuno è prenotato dentro una pausa, l'appuntamento resta leggibile sopra
 * il tratteggio, ed è proprio la cosa da notare.
 *
 * Un clic qui non apre «nuovo appuntamento»: prenotare dentro un permesso si
 * può ancora dal pulsante «Nuovo», che lo segnala, ma non per sbaglio.
 */
function AbsenceBlock({ absence, date, gridHeight, timeToY, who, stackIndex = 0 }: {
  absence: Absence
  date: Date
  gridHeight: number
  timeToY: (d: Date) => number
  /** Nome del collaboratore: serve nella settimana, dove la colonna è condivisa. */
  who?: string
  stackIndex?: number
}) {
  // Nella striscia della settimana «tutto il giorno» lo dice la striscia stessa,
  // e in una riga sola non ci starebbe.
  const striscia = isFullDay(absence) && who !== undefined
  const label = striscia
    ? [who, ABSENCE_TYPE_LABEL[absence.type] ?? 'Assenza', absence.notes?.trim()].filter(Boolean).join(' · ')
    : [who, absenceLabel(absence)].filter(Boolean).join(' · ')
  let top: number
  let height: number
  if (isFullDay(absence)) {
    if (who !== undefined) {
      // Settimana: una striscia in cima, una sotto l'altra se sono più d'una.
      top = stackIndex * 24
      height = 22
    } else {
      top = 0
      height = gridHeight
    }
  } else {
    const [sh, sm] = absence.start_time!.split(':').map(Number)
    const [eh, em] = absence.end_time!.split(':').map(Number)
    const start = toDate(date); start.setHours(sh, sm, 0, 0)
    const end = toDate(date); end.setHours(eh, em, 0, 0)
    top = Math.max(0, timeToY(start))
    height = Math.max(Math.min(timeToY(end), gridHeight) - top, 18)
  }

  return (
    <div
      className="absolute left-0.5 right-0.5 z-[5] overflow-hidden border border-dashed border-ink-3/60 bg-background/60 px-1.5 py-0.5 cursor-default"
      style={{ top, height, ...ABSENCE_STRIPES }}
      title={label}
      onClick={e => e.stopPropagation()}
    >
      {/* A capo invece che troncata: nelle colonne strette della settimana
          l'orario del permesso è proprio la parte che si perderebbe. */}
      <p className="text-[12px] leading-tight text-ink-2 font-medium break-words">
        {label}
      </p>
    </div>
  )
}

// ── Mobile agenda ─────────────────────────────────────────────────

/**
 * Phone view of a single day: appointments as a chronological list.
 *
 * The desktop grid packs one column per collaborator, which at 375px leaves
 * each column ~80px wide and pushes later collaborators off-screen entirely.
 * A list keeps every appointment readable and tappable, and shows only the
 * hours that actually have something in them instead of 12 hours of blank grid.
 */
function AgendaView({
  date, appointments, absences, extraDays, collaborators, inArrivo, nonArrivati,
  onAppointmentClick, onCreate,
}: {
  date: Date
  appointments: Appointment[]
  absences: Absence[]
  extraDays: ExtraWorkDay[]
  collaborators: Collaborator[]
  /** Il giorno non è ancora arrivato: «nessun appuntamento» sarebbe falso. */
  inArrivo: boolean
  nonArrivati: boolean
  onAppointmentClick: (a: Appointment) => void
  onCreate: () => void
}) {
  const dayAppts = appointments
    .filter(a => isSameDay(parseISO(a.start_time), date))
    .sort((a, b) => parseISO(a.start_time).getTime() - parseISO(b.start_time).getTime())

  const collabById = new Map(collaborators.map(c => [c.id, c]))
  const dayAbsences = absencesOn(absences, date)
  const giorno = format(date, 'yyyy-MM-dd')
  const dayExtras = extraDays.filter(e => e.date === giorno)

  return (
    <div className="lg:hidden flex-1">
      {/* Assenze e permessi del giorno in cima: dicono chi manca e quando,
          prima di leggere gli appuntamenti. */}
      {dayAbsences.length > 0 && (
        <div className="space-y-2 mb-2">
          {dayAbsences.map(a => (
            <div
              key={a.id}
              className="p-3 border border-dashed border-ink-3/60 text-ink-2 text-[14px]"
              style={ABSENCE_STRIPES}
            >
              <span className="font-heading text-[16px] text-foreground">
                {collabById.get(a.collaborator_id)?.first_name}
              </span>
              {' · '}{absenceLabel(a)}
            </div>
          ))}
        </div>
      )}
      {/* Orari diversi dal solito, subito sotto: dicono chi comincia prima
          o finisce dopo, che in una lista di soli appuntamenti non si vede. */}
      {dayExtras.length > 0 && (
        <div className="space-y-2 mb-2">
          {dayExtras.map(e => (
            <div key={e.id} className="p-3 border border-border border-l-2 border-l-primary text-ink-2 text-[14px]">
              <span className="font-heading text-[16px] text-foreground">
                {collabById.get(e.collaborator_id)?.first_name}
              </span>
              {' · '}{extraDayLabel(e)}
            </div>
          ))}
        </div>
      )}
      {dayAppts.length === 0 && inArrivo ? (
        <SkeletonList rows={4} />
      ) : dayAppts.length === 0 && nonArrivati ? null : dayAppts.length === 0 ? (
        <div className="card">
          <EmptyState
            icon={CalendarIcon}
            title="Nessun appuntamento"
            description={`Niente in programma per ${format(date, 'EEEE d MMMM', { locale: it })}.`}
            action={
              <button onClick={onCreate} className="btn-primary">
                <Plus className="w-4 h-4" /> Nuovo appuntamento
              </button>
            }
          />
        </div>
      ) : (
        <div className="space-y-2">
          {dayAppts.map(appt => {
            const start = parseISO(appt.start_time)
            const end = parseISO(appt.end_time)
            const collab = collabById.get(appt.collaborator_id)

            return (
              <button
                key={appt.id}
                onClick={() => onAppointmentClick(appt)}
                className={clsx(
                  'w-full text-left p-3.5 flex items-stretch gap-3.5 transition-colors hover:border-primary',
                  apptBlock(appt.status)
                )}
                style={apptColor(appt)}
              >
                {/* Time rail */}
                <div className="flex flex-col items-end shrink-0 w-11">
                  <span className="font-heading text-[17px] leading-tight text-foreground tabular-nums">
                    {format(start, 'HH:mm')}
                  </span>
                  <span className="text-[11px] leading-tight text-ink-3 tabular-nums">
                    {format(end, 'HH:mm')}
                  </span>
                </div>

                <span className="w-px bg-rule shrink-0" aria-hidden="true" />

                <div className="min-w-0 flex-1">
                  <p className="font-heading text-[18px] leading-tight tracking-[0.02em] text-foreground truncate">
                    <SegnoNonArrivato appuntamento={appt} />{appt.client_name || 'Cliente'}
                  </p>
                  {serviceLabel(appt) && (
                    <p className="text-[14px] text-ink-2 truncate mt-0.5">{serviceLabel(appt)}</p>
                  )}
                  {collab && (
                    <p className="text-[13px] text-ink-3 truncate mt-0.5">
                      {collab.first_name} {collab.last_name}
                    </p>
                  )}
                  <div className="flex items-center gap-2 mt-2">
                    <span className={clsx('status-badge', `status-${appt.status}`)}>
                      {STATUS_LABELS[appt.status] ?? appt.status}
                    </span>
                    {appt.total_price !== undefined && (
                      <span className="amount text-[13px] ml-auto">
                        €{appt.total_price.toFixed(2)}
                      </span>
                    )}
                  </div>
                </div>
              </button>
            )
          })}
        </div>
      )}
    </div>
  )
}

// ── Week day column ───────────────────────────────────────────────

function WeekDayColumn({ date, collaborators, appointments, absences, extraDays, startHour, gridHeight, timeToY, durationToH, onSlotClick, onAppointmentClick, dragState, didDrag, onDrop, onDropOnAppointment }: {
  date: Date
  collaborators: Collaborator[]
  appointments: Appointment[]
  absences: Absence[]
  extraDays: ExtraWorkDay[]
  startHour: number
  gridHeight: number
  timeToY: (d: Date) => number
  durationToH: (s: Date, e: Date) => number
  onSlotClick: (d: Date) => void
  onAppointmentClick: (a: Appointment) => void
  dragState: React.MutableRefObject<DragState | null>
  didDrag: React.MutableRefObject<boolean>
  onDrop: (relativeY: number, collaboratorId: number) => void
  onDropOnAppointment: (target: Appointment) => void
}) {
  const isToday = isSameDay(date, adesso())
  return (
    <div className="flex-1 min-w-[80px] border-l border-rule">
      <div className={clsx('h-14 band px-2 flex flex-col justify-center overflow-hidden', isToday && 'bg-primary/10')}>
        <span className={clsx(
          'font-heading text-[15px] leading-tight tracking-[0.03em] truncate first-letter:uppercase',
          isToday ? 'text-primary-dark' : 'text-foreground'
        )}>
          {format(date, 'EEE', { locale: it })}
        </span>
        <span className="text-[11px] leading-tight text-ink-3 tabular-nums truncate">
          {format(date, 'd MMM', { locale: it })}
        </span>
      </div>
      <div
        className="relative"
        style={{ height: gridHeight }}
        onClick={(e) => {
          if (didDrag.current) return
          const rect = (e.currentTarget as HTMLElement).getBoundingClientRect()
          const y = e.clientY - rect.top
          const totalMin = (y / SLOT_HEIGHT) * 30
          const slotMin = Math.floor(totalMin / 30) * 30
          const slotDate = toDate(date)
          slotDate.setHours(startHour + Math.floor(slotMin / 60), slotMin % 60, 0, 0)
          onSlotClick(slotDate)
        }}
        onDragOver={(e) => { e.preventDefault(); e.dataTransfer.dropEffect = 'move' }}
        onDrop={(e) => {
          e.preventDefault()
          const rect = (e.currentTarget as HTMLElement).getBoundingClientRect()
          const collaboratorId = dragState.current?.collaboratorId ?? collaborators[0]?.id ?? 0
          onDrop(e.clientY - rect.top, collaboratorId)
          appenaTrascinato(didDrag)
        }}
      >
        {Array.from({ length: gridHeight / SLOT_HEIGHT }, (_, i) => (
          <div key={i} className={clsx('absolute left-0 right-0 border-t', i % 2 === 0 ? 'border-rule' : 'border-rule-soft')} style={{ top: i * SLOT_HEIGHT }} />
        ))}
        <AfterClosingBand startHour={startHour} gridHeight={gridHeight} />
        {/* Qui la colonna è di tutti: prima delle 8 si apre solo da quando
            comincia il primo straordinario di quel giorno, se c'è. */}
        {(() => {
          const giorno = format(date, 'yyyy-MM-dd')
          const apre = Math.min(
            OPEN_HOUR * 60,
            ...extraDays.filter(e => e.date === giorno).map(e => minutiOrario(e.start_time)),
          )
          return startHour * 60 < apre
            ? <OffHoursBlock da={startHour * 60} a={apre} startHour={startHour} />
            : null
        })()}
        <NowRule date={date} timeToY={timeToY} gridHeight={gridHeight} />
        {/* Nella settimana i collaboratori condividono la colonna: le giornate
            intere diventano una striscia in cima, non un velo su tutto il giorno. */}
        {absencesOn(absences, date).map((a, i) => (
          <AbsenceBlock
            key={a.id} absence={a} date={date} gridHeight={gridHeight} timeToY={timeToY}
            who={collaborators.find(c => c.id === a.collaborator_id)?.first_name}
            stackIndex={i}
          />
        ))}
        {appointments.map(appt => {
          const collab = collaborators.find(c => c.id === appt.collaborator_id)
          const start = parseISO(appt.start_time)
          const end = parseISO(appt.end_time)
          const top = timeToY(start)
          const height = Math.max(durationToH(start, end), 20)
          return (
            <div
              key={appt.id}
              draggable
              className={clsx(
                'absolute left-0.5 right-0.5 px-1 py-0.5 overflow-hidden z-10',
                'cursor-grab active:cursor-grabbing hover:border-primary transition-colors',
                apptBlock(appt.status)
              )}
              style={{ top, height, ...apptColor(appt) }}
              title={[appt.client_name, serviceLabel(appt), collab?.first_name].filter(Boolean).join(' · ')}
              onDragStart={() => {
                didDrag.current = false
                dragState.current = {
                  id: appt.id,
                  durationMin: differenceInMinutes(end, start),
                  collaboratorId: appt.collaborator_id,
                }
              }}
              onDragOver={(e) => { e.preventDefault(); e.stopPropagation(); e.dataTransfer.dropEffect = 'move' }}
              onDrop={(e) => { e.preventDefault(); e.stopPropagation(); onDropOnAppointment(appt); appenaTrascinato(didDrag) }}
              onClick={(e) => { e.stopPropagation(); onAppointmentClick(appt) }}
            >
              {/* The collaborator is named on the block, not signalled by a hue. */}
              <p className="font-heading text-[14px] leading-tight tracking-[0.02em] truncate"><SegnoNonArrivato appuntamento={appt} />{appt.client_name}</p>
              {serviceLabel(appt) && (
                <p className="text-[11px] leading-tight truncate text-ink-2">{serviceLabel(appt)}</p>
              )}
              {collab && (
                <p className="text-[11px] leading-tight truncate text-ink-3">{collab.first_name}</p>
              )}
            </div>
          )
        })}
      </div>
    </div>
  )
}

// ── Appointment modal ─────────────────────────────────────────────

function AppointmentModal({
  appointment, appointments, onClose, onConfirm, onReject, onComplete, onCheckout,
  inCorso, errore, onCancel, onInvalidate,
}: {
  appointment: Appointment
  appointments: Appointment[]
  onClose: () => void
  onConfirm: () => void
  onReject: (reason?: string) => void
  onComplete: (visitNotes?: string) => void
  onCheckout: (data: Parameters<typeof checkoutAppointment>[1]) => void
  inCorso: boolean
  errore: string
  onCancel: (reason?: string) => void
  onInvalidate: () => void
}) {
  // La cassa è dell'admin: i collaboratori chiudono la visita, non incassano.
  const isAdmin = useAuthStore(s => s.user?.role === 'admin')
  const [showCheckout, setShowCheckout] = useState(false)
  const [payMethod, setPayMethod] = useState<'contanti' | 'carta' | null>(null)
  const [payAmount, setPayAmount] = useState((appointment.amount_due ?? appointment.total_price ?? 0).toFixed(2))
  const paid = appointment.paid_amount != null
  const buono = appointment.gift_card_amount ?? 0
  // Il buono regalo copre tutti i servizi: si chiude senza incassare niente,
  // tranne eventuali prodotti.
  const coperta = !paid && !!appointment.settled
  const canCheckout = isAdmin && !paid && !(coperta && appointment.status === 'completed') &&
    (appointment.status === 'confirmed' || appointment.status === 'completed')
  const amountValue = coperta ? 0 : Number(payAmount.replace(',', '.'))
  const [righeVendita, setRigheVendita] = useState<RigaVendita[]>([])
  const venditaOk = righeVendita.every(rigaValida)
  const totaleVendita = totaleProdotti(righeVendita)
  const totaleIncasso = (amountValue > 0 ? amountValue : 0) + totaleVendita
  const daPagare = !coperta || totaleVendita > 0
  const [rejectReason, setRejectReason] = useState('')
  const [showRejectForm, setShowRejectForm] = useState(false)
  const [showCancelForm, setShowCancelForm] = useState(false)
  const [showCompleteForm, setShowCompleteForm] = useState(false)
  const [visitNotes, setVisitNotes] = useState(appointment.visit_notes ?? '')
  const [cancelReason, setCancelReason] = useState('')
  const [showEarlyEnd, setShowEarlyEnd] = useState(false)
  const [earlyHours, setEarlyHours] = useState('')
  const [earlyMinutes, setEarlyMinutes] = useState('')
  const [earlyEndError, setEarlyEndError] = useState('')
  const [showResize, setShowResize] = useState(false)
  const [resizeHours, setResizeHours] = useState('')
  const [resizeMinutes, setResizeMinutes] = useState('')
  const [resizeError, setResizeError] = useState('')

  const apptStart = parseISO(appointment.start_time)
  const apptEnd = parseISO(appointment.end_time)

  const updateMut = useMutation({
    mutationFn: (data: Parameters<typeof updateAppointment>[1]) =>
      // Accorciando non si finisce su nessuno: il controllo serve ad allungare,
      // se intanto qualcuno ha prenotato subito dopo.
      updateAppointment(appointment.id, data, { controlla: true }),
    onSuccess: () => { onInvalidate(); onClose() },
  })

  const handleSaveEarlyEnd = () => {
    setEarlyEndError('')
    const newEnd = orarioNelGiorno(apptStart, earlyHours, earlyMinutes)
    if (!newEnd) {
      setEarlyEndError('Inserisci un orario valido.')
      return
    }
    if (newEnd <= apptStart) {
      setEarlyEndError(`L'orario deve essere dopo ${format(apptStart, 'HH:mm')}.`)
      return
    }
    if (newEnd >= apptEnd) {
      setEarlyEndError(`L'orario deve essere prima di ${format(apptEnd, 'HH:mm')}.`)
      return
    }
    updateMut.mutate({ end_time: newEnd.toISOString() })
  }

  const handleSaveResize = () => {
    setResizeError('')
    const newEnd = orarioNelGiorno(apptStart, resizeHours, resizeMinutes)
    if (!newEnd) {
      setResizeError('Inserisci un orario valido.')
      return
    }
    if (newEnd <= apptStart) {
      setResizeError(`L'orario deve essere dopo ${format(apptStart, 'HH:mm')}.`)
      return
    }
    // Check overlaps with other appointments of the same collaborator
    const conflict = appointments.find(a => {
      if (a.id === appointment.id) return false
      if (a.collaborator_id !== appointment.collaborator_id) return false
      const aStart = parseISO(a.start_time)
      const aEnd = parseISO(a.end_time)
      return aStart < newEnd && aEnd > apptStart
    })
    if (conflict) {
      setResizeError(
        `Sovrapposizione con l'appuntamento di ${conflict.client_name} (${format(parseISO(conflict.start_time), 'HH:mm')}–${format(parseISO(conflict.end_time), 'HH:mm')}).`
      )
      return
    }
    updateMut.mutate({ end_time: newEnd.toISOString() })
  }

  return (
    <Sheet onClose={onClose} title="Appuntamento" size="md">
      {/* The record itself, read as a ruled list of entries. */}
      <div className="border-t border-rule-soft">
        <AvvisoNonArrivato appuntamento={appointment} />
        <Row label="Cliente" value={appointment.client_name ?? '–'} />
        {/* Il telefono qui e non solo nella scheda cliente: senza internet la
            scheda non si apre, e richiamarla è la prima cosa da fare. */}
        {appointment.client_phone && (
          <div className="flex gap-2">
            <span className="text-xs text-muted-foreground w-24 flex-shrink-0">Telefono:</span>
            <a href={`tel:${appointment.client_phone.replace(/\s/g, '')}`} className="text-sm font-medium text-primary tabular-nums hover:underline">
              {appointment.client_phone}
            </a>
          </div>
        )}
        <Row label="Collaboratore" value={appointment.collaborator_name ?? '–'} />
        <Row label="Orario" value={`${format(apptStart, 'dd/MM/yyyy HH:mm')} → ${format(apptEnd, 'HH:mm')}`} />
        <Row label="Totale" value={`€${(appointment.total_price ?? 0).toFixed(2)}`} />
        <Row label="Origine" value={appointment.origin === 'online' ? 'Prenotazione online' : 'Inserito dal salone'} />
        {appointment.replaces_start_time && (
          <Row
            label="Modifica di"
            value={`${format(parseISO(appointment.replaces_start_time), 'dd/MM/yyyy HH:mm')}${appointment.replaces_collaborator_name ? ` · ${appointment.replaces_collaborator_name}` : ''}${appointment.status === 'pending' ? ' — si annulla confermando questa' : ''}`}
          />
        )}
        <div className="flex gap-3 py-2.5 border-b border-rule-soft">
          <span className="kicker w-28 shrink-0 pt-1">Stato</span>
          <span className={clsx('status-badge', `status-${appointment.status}`)}>
            {STATUS_LABELS[appointment.status] ?? appointment.status}
          </span>
        </div>
        {appointment.notes && <Row label="Note" value={appointment.notes} />}
        {appointment.visit_notes && <Row label="Nota visita" value={appointment.visit_notes} />}
        {buono > 0 && <Row label="Buono regalo" value={`€${buono.toFixed(2)}`} />}
        {buono > 0 && !paid && (
          <Row
            label="Resta"
            value={coperta ? 'Niente: saldato col buono' : `€${(appointment.amount_due ?? 0).toFixed(2)}`}
          />
        )}
        {paid && (
          <Row
            label="Incassato"
            value={`€${(appointment.paid_amount ?? 0).toFixed(2)} · ${appointment.paid_method ?? ''}`}
          />
        )}
        {appointment.products_paid_amount != null && (
          <Row label="Prodotti" value={`€${appointment.products_paid_amount.toFixed(2)}`} />
        )}
      </div>

      {/* Actions */}
      <div className="pt-4 flex flex-wrap gap-2">
        {appointment.status === 'pending' && (
          <>
            <button onClick={onConfirm} disabled={inCorso} className="btn-primary btn-sm disabled:opacity-50">
              <Check className="w-4 h-4" /> {inCorso ? 'Un attimo…' : 'Conferma'}
            </button>
            <button onClick={() => setShowRejectForm(true)} className="btn-danger-outline btn-sm">
              <X className="w-4 h-4" /> Rifiuta
            </button>
          </>
        )}
        {canCheckout && !showCheckout && !showCompleteForm && (
          <button onClick={() => setShowCheckout(true)} className="btn-primary btn-sm">
            <Euro className="w-4 h-4" /> {coperta ? 'Chiudi, è saldato' : 'Incassa'}
          </button>
        )}
        {appointment.status === 'confirmed' && !showCompleteForm && !showCheckout && (
          <button
            onClick={() => setShowCompleteForm(true)}
            className={isAdmin ? 'btn-secondary btn-sm' : 'btn-primary btn-sm'}
          >
            <Check className="w-4 h-4" /> Segna completato
          </button>
        )}
        {!['completed', 'cancelled', 'rejected'].includes(appointment.status) && !showEarlyEnd && !showResize && (
          <>
            <button onClick={() => {
                const mid = daMillisecondi((apptStart.getTime() + apptEnd.getTime()) / 2)
                setEarlyHours(String(mid.getHours()))
                setEarlyMinutes(String(mid.getMinutes()))
                setShowEarlyEnd(true)
              }} className="btn-secondary btn-sm">
              Termina prima
            </button>
            <button onClick={() => {
                setResizeHours(String(apptEnd.getHours()))
                setResizeMinutes(String(apptEnd.getMinutes()))
                setShowResize(true)
              }} className="btn-secondary btn-sm">
              Ridimensiona
            </button>
            <button onClick={() => setShowCancelForm(true)} className="btn-danger-outline btn-sm">
              <X className="w-4 h-4" /> Annulla appuntamento
            </button>
          </>
        )}
      </div>

      {errore && <div className="mt-3"><Errore>{errore}</Errore></div>}

      {/* Early end input */}
      {showEarlyEnd && (
        <div className="mt-4 border-t border-rule pt-4 space-y-2">
          <span className="kicker">Orario di fine anticipata</span>
          <div className="flex items-center gap-1.5 flex-wrap">
            <input
              type="number" min="0" max="23" placeholder="HH"
              className="input w-16 text-center tabular-nums"
              value={earlyHours}
              onChange={e => setEarlyHours(e.target.value)}
            />
            <span className="text-ink-3">:</span>
            <input
              type="number" min="0" max="59" placeholder="MM"
              className="input w-16 text-center tabular-nums"
              value={earlyMinutes}
              onChange={e => setEarlyMinutes(e.target.value)}
            />
            <button
              className="btn-primary btn-sm ml-2"
              disabled={updateMut.isPending}
              onClick={handleSaveEarlyEnd}
            >
              {updateMut.isPending ? '...' : 'Salva'}
            </button>
            <button
              className="btn-secondary btn-sm"
              onClick={() => { setShowEarlyEnd(false); setEarlyEndError('') }}
            >
              Annulla
            </button>
          </div>
          {earlyEndError && <p className="text-xs text-danger">{earlyEndError}</p>}
          {updateMut.isError && <p className="text-xs text-danger">{errorText(updateMut.error)}</p>}
        </div>
      )}

      {/* Resize input */}
      {showResize && (
        <div className="mt-4 border-t border-rule pt-4 space-y-2">
          <span className="kicker">
            Nuovo orario di fine (attuale: <span className="tabular-nums">{format(apptEnd, 'HH:mm')}</span>)
          </span>
          <div className="flex items-center gap-1.5 flex-wrap">
            <input
              type="number" min="0" max="23" placeholder="HH"
              className="input w-16 text-center tabular-nums"
              value={resizeHours}
              onChange={e => setResizeHours(e.target.value)}
            />
            <span className="text-ink-3">:</span>
            <input
              type="number" min="0" max="59" placeholder="MM"
              className="input w-16 text-center tabular-nums"
              value={resizeMinutes}
              onChange={e => setResizeMinutes(e.target.value)}
            />
            <button
              className="btn-primary btn-sm ml-2"
              disabled={updateMut.isPending}
              onClick={handleSaveResize}
            >
              {updateMut.isPending ? '...' : 'Salva'}
            </button>
            <button
              className="btn-secondary btn-sm"
              onClick={() => { setShowResize(false); setResizeError('') }}
            >
              Annulla
            </button>
          </div>
          {resizeError && <p className="text-xs text-danger">{resizeError}</p>}
          {updateMut.isError && <p className="text-xs text-danger">{errorText(updateMut.error)}</p>}
        </div>
      )}

      {/* Chiudere la visita è il momento in cui si sa cosa scrivere — il
          colore usato, come ha reagito il capello, cosa rifare la volta dopo.
          Un campo per visita e non uno solo in anagrafica: lì la nota di oggi
          cancellerebbe quella di tre mesi fa. Resta facoltativo: «Completa» da
          solo è un clic, che è come si usa a salone pieno. */}
      {showCompleteForm && (
        <div className="mt-4 border-t border-rule pt-4 space-y-2">
          <span className="kicker">Nota della visita (facoltativa)</span>
          <textarea
            className="input text-sm" rows={3} autoFocus
            placeholder="Colore usato, tempi di posa, come ha reagito il capello…"
            value={visitNotes}
            onChange={e => setVisitNotes(e.target.value)}
          />
          <p className="text-xs text-muted-foreground">
            La legge solo il salone: dal portale la cliente non la vede.
          </p>
          <div className="flex gap-2">
            <button onClick={() => setShowCompleteForm(false)} className="btn-secondary btn-sm flex-1">
              Indietro
            </button>
            <button
              onClick={() => onComplete(visitNotes.trim() || undefined)}
              disabled={inCorso}
              className="btn-primary btn-sm flex-1 disabled:opacity-50"
            >
              <Check className="w-4 h-4" /> {inCorso ? 'Un attimo…' : 'Completa'}
            </button>
          </div>
        </div>
      )}

      {/* Incassa: l'importo è quello dei servizi ma si può cambiare (sconto,
          servizio cambiato); i prodotti venduti si aggiungono sotto e vanno in
          un incasso a parte. Il metodo va scelto, non c'è un predefinito —
          un «contanti» lasciato lì per distrazione sbaglierebbe la cassa. */}
      {showCheckout && (
        <div className="mt-4 border-t border-rule pt-4 space-y-3">
          <span className="kicker">{coperta ? 'Chiudi la visita' : 'Incassa'}</span>
          {coperta ? (
            <p className="text-sm text-ink-2">
              I servizi sono già coperti dal buono regalo (€{buono.toFixed(2)}).
            </p>
          ) : (
            <div>
              <label htmlFor="pay_amount" className="label block mb-1">Servizi (€)</label>
              <input
                id="pay_amount"
                className="input text-lg tabular-nums"
                inputMode="decimal"
                value={payAmount}
                onChange={e => setPayAmount(e.target.value)}
              />
              {buono > 0 && (
                <p className="text-xs text-muted-foreground mt-1.5">
                  Totale €{(appointment.total_price ?? 0).toFixed(2)}, di cui €{buono.toFixed(2)} già pagati col buono regalo.
                </p>
              )}
            </div>
          )}
          <ProdottiVenduti righe={righeVendita} onChange={setRigheVendita} />
          {righeVendita.length > 0 && (
            <p className="text-sm flex justify-between border-t border-rule-soft pt-2">
              <span className="text-ink-2">Prodotti €{totaleVendita.toFixed(2)}</span>
              <span className="tabular-nums font-medium">Totale €{totaleIncasso.toFixed(2)}</span>
            </p>
          )}
          {daPagare && <div className="grid grid-cols-2 gap-2" role="radiogroup" aria-label="Metodo di pagamento">
            {([
              ['contanti', 'Contanti', Banknote],
              ['carta', 'Carta', CreditCard],
            ] as const).map(([value, label, Icon]) => (
              <button
                key={value}
                type="button"
                role="radio"
                aria-checked={payMethod === value}
                onClick={() => setPayMethod(value)}
                className={clsx(
                  'flex items-center justify-center gap-2 py-3 border text-sm transition-colors',
                  payMethod === value
                    ? 'border-primary bg-primary/10 text-foreground font-medium'
                    : 'border-border text-ink-2 hover:border-primary/60',
                )}
              >
                <Icon className="w-4 h-4" /> {label}
              </button>
            ))}
          </div>}
          {appointment.status === 'confirmed' && (
            <textarea
              className="input text-sm" rows={2}
              placeholder="Nota della visita (facoltativa): colore usato, tempi di posa…"
              value={visitNotes}
              onChange={e => setVisitNotes(e.target.value)}
            />
          )}
          <div className="flex gap-2">
            <button onClick={() => setShowCheckout(false)} className="btn-secondary btn-sm flex-1">
              Indietro
            </button>
            <button
              onClick={() => onCheckout({
                // Senza niente da pagare il metodo non viene registrato.
                method: payMethod ?? 'contanti',
                amount: amountValue,
                visit_notes: visitNotes.trim() || undefined,
                products: righeVendita.length > 0
                  ? righeVendita.map(r => ({
                      product_id: r.product.id, quantity: r.quantity, unit_price: prezzoRiga(r),
                    }))
                  : undefined,
              })}
              disabled={(daPagare && !payMethod) || (!coperta && !(amountValue > 0)) || !venditaOk || inCorso}
              className="btn-primary btn-sm flex-1 disabled:opacity-50"
            >
              <Euro className="w-4 h-4" />
              {inCorso
                ? 'Un attimo…'
                : !daPagare ? 'Chiudi la visita' : `Incassa €${totaleIncasso.toFixed(2)}${payMethod ? ` · ${payMethod}` : ''}`}
            </button>
          </div>
        </div>
      )}

      {showRejectForm && (
        <div className="mt-4 border-t border-rule pt-4 space-y-2">
          <textarea
            className="input text-sm" rows={2}
            placeholder="Motivo, lo legge la cliente (opzionale)"
            value={rejectReason}
            onChange={e => setRejectReason(e.target.value)}
          />
          <AvvisoCliente appuntamento={appointment} />
          <button onClick={() => onReject(rejectReason || undefined)} disabled={inCorso} className="btn-danger btn-sm disabled:opacity-50">
            {inCorso ? 'Un attimo…' : 'Conferma rifiuto'}
          </button>
        </div>
      )}

      {/* Cancel form */}
      {showCancelForm && (
        <div className="mt-4 border-t border-rule pt-4 space-y-2">
          <p className="text-sm text-danger border-l-2 border-danger bg-danger/[0.08] px-3 py-2.5">
            Annullare questo appuntamento?
          </p>
          <textarea
            className="input text-sm"
            rows={2}
            placeholder="Motivo, lo legge la cliente (opzionale)"
            value={cancelReason}
            onChange={e => setCancelReason(e.target.value)}
          />
          <AvvisoCliente appuntamento={appointment} />
          <div className="flex gap-2">
            <button onClick={() => setShowCancelForm(false)} className="btn-secondary btn-sm flex-1">
              Indietro
            </button>
            <button onClick={() => onCancel(cancelReason || undefined)} disabled={inCorso} className="btn-danger btn-sm flex-1 disabled:opacity-50">
              {inCorso ? 'Un attimo…' : 'Conferma annullamento'}
            </button>
          </div>
        </div>
      )}
    </Sheet>
  )
}

// ── Create appointment modal ──────────────────────────────────────

function CreateAppointmentModal({ initialSlot, collaborators, closedWeekdays, closedDates, onClose, onCreated }: {
  initialSlot: { date: Date; collaboratorId: number } | null
  collaborators: Collaborator[]
  closedWeekdays: number[]
  closedDates: ChiusuraSalone[]
  onClose: () => void
  onCreated: () => void
}) {
  const qc = useQueryClient()
  const isAdmin = useAuthStore(s => s.user?.role === 'admin')
  const [clientSearch, setClientSearch] = useState('')
  const [clientDropdownOpen, setClientDropdownOpen] = useState(false)
  const [selectedClientId, setSelectedClientId] = useState<number | null>(null)

  // Cliente nuova, segnata qui senza passare dalla pagina Clienti: nome,
  // cognome e — se c'è — il telefono. Nessun account: se un giorno si
  // registra dal portale con lo stesso nome e numero, ritrova questa scheda.
  const [newClient, setNewClient] = useState<{ first_name: string; last_name: string; phone: string } | null>(null)
  // Finché l'elenco non si ricarica la cliente appena creata non c'è dentro:
  // senza questa copia il campo tornerebbe a «Seleziona cliente…».
  const [createdClient, setCreatedClient] = useState<Client | null>(null)
  const createClientMut = useMutation({
    mutationFn: createClient,
    onSuccess: (c) => {
      setCreatedClient(c)
      setSelectedClientId(c.id)
      setNewClient(null)
      qc.invalidateQueries({ queryKey: ['clients-all'] })
      qc.invalidateQueries({ queryKey: ['clients'] })
    },
  })

  const openNewClient = () => {
    // Quello che si è già scritto nella ricerca non va riscritto: se sono
    // cifre è un numero, altrimenti nome e cognome.
    const q = clientSearch.trim()
    const isPhone = q !== '' && /^[+\d\s]+$/.test(q)
    const [first, ...rest] = isPhone ? [''] : q.split(/\s+/)
    setNewClient({ first_name: first ?? '', last_name: rest.join(' '), phone: isPhone ? q : '' })
    createClientMut.reset()
    setClientDropdownOpen(false)
    setClientSearch('')
  }
  const [selectedCollabId, setSelectedCollabId] = useState<number>(
    initialSlot?.collaboratorId ?? collaborators[0]?.id ?? 0
  )
  const initDate = initialSlot?.date ?? adesso()
  const [selectedDate, setSelectedDate] = useState<Date>(initDate)
  const [hours, setHours] = useState(String(initDate.getHours()))
  const [minutes, setMinutes] = useState(String(Math.floor(initDate.getMinutes() / 30) * 30))
  // Le ore dell'orologio: 8–19, dodici come su un quadrante, più quelle che
  // lo straordinario del collaboratore scelto aggiunge **quel giorno** — le 7
  // per Flavia il sabato dalle 07:30, non per chi quel sabato comincia alle 8.
  const meseDa = format(startOfMonth(selectedDate), 'yyyy-MM-dd')
  const meseA = format(endOfMonth(selectedDate), 'yyyy-MM-dd')
  const { data: straordinariMese } = useQuery({
    queryKey: ['extra-days-range', meseDa, meseA],
    queryFn: () => getExtraDaysInRange(meseDa, meseA),
  })
  const giornoScelto = format(selectedDate, 'yyyy-MM-dd')
  const suoiStraordinari = (straordinariMese ?? []).filter(
    e => e.collaborator_id === selectedCollabId && e.date === giornoScelto
  )
  const primaOra = Math.min(
    OPEN_HOUR,
    ...suoiStraordinari.map(e => Math.floor(minutiOrario(e.start_time) / 60)),
    // Finché non sono arrivati, l'ora del clic resta: è quella giusta.
    ...(straordinariMese ? [] : [Number(hours)]),
  )
  const dopoUltima = Math.max(
    LATE_HOUR,
    ...suoiStraordinari.map(e => Math.ceil(minutiOrario(e.end_time) / 60)),
  )
  const ore = Array.from({ length: dopoUltima - primaOra }, (_, i) => i + primaOra)
  const passo = 360 / ore.length
  // Cambiando collaboratore o giorno l'ora scelta può uscire dall'orologio:
  // la si riporta dentro invece di lasciare una lancetta che punta nel vuoto.
  useEffect(() => {
    if (!straordinariMese) return
    const h = Number(hours)
    if (h < primaOra) setHours(String(primaOra))
    else if (h >= dopoUltima) setHours(String(dopoUltima - 1))
  }, [straordinariMese, primaOra, dopoUltima, hours])

  const startTime = useMemo(() => {
    const h = hours.padStart(2, '0')
    const m = String(minutes).padStart(2, '0')
    return format(selectedDate, `yyyy-MM-dd'T'${h}:${m}`)
  }, [selectedDate, hours, minutes])

  const [selectedServiceIds, setSelectedServiceIds] = useState<number[]>([])
  const [notes, setNotes] = useState('')
  const [confirmClosed, setConfirmClosed] = useState(false)

  const clientiQ = useQuery({
    queryKey: ['clients-all'],
    queryFn: () => getAllClients(),
  })

  const { data: absencesData } = useQuery({
    queryKey: ['absences', selectedCollabId],
    queryFn: () => getAbsences(selectedCollabId),
    enabled: selectedCollabId > 0,
  })

  const serviziQ = useQuery({
    queryKey: ['services', 'attivi'],
    queryFn: () => getServices({ active_only: true }),
  })

  const clientsData = clientiQ.data
  const servicesData = serviziQ.data

  const createMut = useMutation({
    mutationFn: ({ dati, forza, sopra }: {
      dati: Parameters<typeof createAppointment>[0]; forza: boolean; sopra: boolean
    }) => createAppointment(dati, { forzaChiusura: forza, controlla: !sopra }),
    onSuccess: onCreated,
  })
  const giaPreso = createMut.isError && motivoErrore(createMut.error) === 'sovrapposizione'

  // Il «crea comunque» vale per quello che si è appena letto: cambiando
  // persona, orario o servizi si ricomincia da capo.
  const { reset: dimenticaErrore } = createMut
  useEffect(() => {
    setConfirmClosed(false)
    dimenticaErrore()
  }, [selectedCollabId, startTime, selectedServiceIds, dimenticaErrore])

  const totalSlots = useMemo(() => {
    const services = servicesData?.items ?? []
    return selectedServiceIds.reduce((sum, id) => {
      const s = services.find(s => s.id === id)
      return sum + (s?.duration_slots ?? 0)
    }, 0)
  }, [selectedServiceIds, servicesData])

  const computedEnd = useMemo(() => {
    if (!startTime || totalSlots === 0) return ''
    const start = parseISO(startTime)
    return format(addMinutes(start, totalSlots * 30), "yyyy-MM-dd'T'HH:mm")
  }, [startTime, totalSlots])

  // Stringhe «HH:mm» dello stesso giorno: il confronto testuale le ordina.
  const chiusura = `${CLOSE_HOUR}:00`
  const afterClosing = startTime.slice(11, 16) >= chiusura
    || (computedEnd !== '' && computedEnd.slice(11, 16) > chiusura)
  const afterLate = computedEnd !== '' && computedEnd.slice(11, 16) > `${LATE_HOUR}:00`

  // Chiusura del salone per data (ferie, festivi): la fa rispettare il
  // server. Un admin conferma e forza, un collaboratore non può prenotare.
  const salonChiuso = closedDates.some(c => {
    const iso = format(selectedDate, 'yyyy-MM-dd')
    return c.dal <= iso && iso <= c.al
  })

  const doCreate = (sopra: boolean) => {
    createMut.mutate({
      dati: {
        client_id: selectedClientId!,
        collaborator_id: selectedCollabId,
        start_time: parseISO(startTime).toISOString(),
        end_time: parseISO(computedEnd).toISOString(),
        service_ids: selectedServiceIds,
        notes: notes || undefined,
      },
      forza: salonChiuso && isAdmin,
      sopra,
    })
  }

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault()
    if (!selectedClientId || !startTime || selectedServiceIds.length === 0) return
    if ((isClosedDay(selectedDate) || permitOverlap) && !confirmClosed) {
      setConfirmClosed(true)
      return
    }
    doCreate(false)
  }

  const allClients = clientsData?.items ?? []
  const filteredClients = clientSearch.trim().length > 0
    ? allClients.filter(c => {
        const q = clientSearch.toLowerCase()
        // Il numero salvato è +39…, quello digitato di solito «333 123…»:
        // si confrontano le sole cifre, o nessuno lo trova e nasce un doppione.
        const cifre = q.replace(/\D/g, '')
        return (
          c.first_name.toLowerCase().includes(q) ||
          c.last_name.toLowerCase().includes(q) ||
          `${c.first_name} ${c.last_name}`.toLowerCase().includes(q) ||
          (cifre.length >= 3 && (c.phone ?? '').replace(/\D/g, '').includes(cifre))
        )
      })
    : allClients
  const selectedClient = allClients.find(c => c.id === selectedClientId)
    ?? (createdClient?.id === selectedClientId ? createdClient : null)

  // Le ultime nove cifre bastano a riconoscere lo stesso numero scritto con o
  // senza +39, spazi o trattini.
  const newClientDigits = (newClient?.phone ?? '').replace(/\D/g, '').slice(-9)
  const samePhone = newClientDigits.length === 9
    ? allClients.filter(c => (c.phone ?? '').replace(/\D/g, '').endsWith(newClientDigits))
    : []
  const services = servicesData?.items ?? []

  // Closed-day logic for mini calendar
  const selectedCollab = collaborators.find(c => c.id === selectedCollabId)
  const absences = absencesData ?? []

  /** Il salone intero è chiuso, per giorno della settimana o per data. */
  const giornoDiChiusura = (d: Date): boolean => {
    const dow = d.getDay() // 0=Sun … 6=Sat
    // Salon-wide closed days from config
    if (closedWeekdays.includes(dow)) return true
    // Chiusure per data (ferie, ponti): stesse stringhe "yyyy-MM-dd" del
    // backend, quindi il confronto fra stringhe ordina giusto.
    const iso = format(d, 'yyyy-MM-dd')
    return closedDates.some(c => c.dal <= iso && iso <= c.al)
  }

  /** Il giorno intero di assenza di chi è scelto, se c'è. */
  const assenzaDi = (d: Date) => {
    // Only an absence without hours closes the day. An hourly permit used to
    // count too, which disabled the whole day in the picker: a two-hour break
    // made the collaborator unbookable from here until midnight.
    return absences.find(a =>
      a.start_time == null && a.end_time == null &&
      isWithinInterval(startOfDay(d), {
        start: startOfDay(parseISO(a.start_date)),
        end: endOfDay(parseISO(a.end_date)),
      })
    )
  }
  const isClosedDay = (d: Date): boolean => giornoDiChiusura(d) || assenzaDi(d) !== undefined
  const assenzaIntera = assenzaDi(selectedDate)

  // The hourly permit the chosen slot runs into, if any. With the day no
  // longer closed by it, this is what stops a booking landing on a break —
  // the calendar grid does not draw absences. All three are salon-local
  // "yyyy-MM-dd" / "HH:mm" strings, so plain comparison orders them.
  const permitOverlap = (() => {
    if (!startTime || !computedEnd) return null
    const giorno = startTime.slice(0, 10)
    const inizio = startTime.slice(11, 16)
    const fine = computedEnd.slice(11, 16)
    return absences.find(a =>
      a.start_time != null && a.end_time != null &&
      a.start_date <= giorno && giorno <= a.end_date &&
      inizio < a.end_time.slice(0, 5) && a.start_time.slice(0, 5) < fine
    ) ?? null
  })()

  return (
    <div className="fixed inset-0 bg-black/40 flex items-start justify-center z-50 p-4 overflow-y-auto">
      <div className="bg-surface shadow-xl w-full max-w-lg my-auto">
        <div className="flex items-center justify-between p-4 border-b border-border sticky top-0 bg-surface z-10">
          <h3 className="font-heading text-lg text-foreground">Nuovo appuntamento</h3>
          <button onClick={onClose}><X className="w-5 h-5" /></button>
        </div>
        <form onSubmit={handleSubmit} className="p-4 space-y-4">
          {/* Client combobox */}
          <div className="relative">
            <label className="label block mb-1">Cliente</label>
            <button
              type="button"
              className="input text-left flex items-center justify-between w-full"
              onClick={() => setClientDropdownOpen(o => !o)}
            >
              <span className={selectedClient ? '' : 'text-muted-foreground'}>
                {selectedClient
                  ? `${selectedClient.first_name} ${selectedClient.last_name}${selectedClient.phone ? ` – ${selectedClient.phone}` : ''}`
                  : 'Seleziona cliente…'}
              </span>
              <ChevronDown className="w-4 h-4 text-muted-foreground shrink-0" />
            </button>
            {clientDropdownOpen && (
              <div className="absolute z-50 mt-1 w-full bg-surface border border-border shadow-lg">
                <div className="p-2 border-b border-border">
                  <input
                    autoFocus
                    className="input text-sm py-1"
                    placeholder="Cerca per nome o telefono…"
                    value={clientSearch}
                    onChange={e => setClientSearch(e.target.value)}
                    onClick={e => e.stopPropagation()}
                  />
                </div>
                <ul className="max-h-48 overflow-y-auto">
                  {!clientsData && (
                    <li className="px-3 py-2 text-sm text-muted-foreground">
                      {clientiQ.isLoading ? 'Carico le clienti…' : <NonCaricato compatto query={clientiQ} />}
                    </li>
                  )}
                  {clientsData && filteredClients.length === 0 && (
                    <li className="px-3 py-2 text-sm text-muted-foreground">
                      Nessun cliente trovato
                      {!isAdmin && '. Una scheda nuova la può creare solo un amministratore.'}
                    </li>
                  )}
                  {filteredClients.map(c => (
                    <li
                      key={c.id}
                      className={clsx(
                        'px-3 py-2 text-sm cursor-pointer flex items-center justify-between',
                        c.id === selectedClientId ? 'bg-primary/10 text-primary font-medium' : 'hover:bg-foreground/[0.05]'
                      )}
                      onClick={() => {
                        setSelectedClientId(c.id)
                        setClientDropdownOpen(false)
                        setClientSearch('')
                      }}
                    >
                      <span>{c.first_name} {c.last_name}</span>
                      {c.phone && <span className="text-muted-foreground text-xs">{c.phone}</span>}
                    </li>
                  ))}
                </ul>
                {/* Le schede nuove le crea solo l'admin, anche per il server. */}
                {isAdmin && (
                  <button
                    type="button"
                    onClick={openNewClient}
                    className="w-full flex items-center gap-2 px-3 py-2.5 text-sm text-primary-dark border-t border-border hover:bg-foreground/[0.05]"
                  >
                    <UserPlus className="w-4 h-4" />
                    Nuova cliente
                  </button>
                )}
              </div>
            )}
          </div>

          {/* Non un <form>: siamo già dentro quello dell'appuntamento, e un
              form annidato non è HTML valido. Invio col pulsante. */}
          {newClient && (
            <div className="border border-border p-3 space-y-3 bg-background">
              <div className="flex items-center justify-between">
                <span className="text-sm font-medium text-foreground">Nuova cliente</span>
                <button type="button" onClick={() => setNewClient(null)} aria-label="Annulla">
                  <X className="w-4 h-4 text-muted-foreground" />
                </button>
              </div>
              <div className="grid grid-cols-2 gap-2">
                <div>
                  <label htmlFor="nc_first" className="label block mb-1">Nome</label>
                  <input
                    id="nc_first"
                    className="input"
                    autoFocus
                    value={newClient.first_name}
                    onChange={e => setNewClient(n => n && ({ ...n, first_name: e.target.value }))}
                  />
                </div>
                <div>
                  <label htmlFor="nc_last" className="label block mb-1">Cognome</label>
                  <input
                    id="nc_last"
                    className="input"
                    value={newClient.last_name}
                    onChange={e => setNewClient(n => n && ({ ...n, last_name: e.target.value }))}
                  />
                </div>
              </div>
              <div>
                <label htmlFor="nc_phone" className="label block mb-1">Telefono</label>
                <input
                  id="nc_phone"
                  className="input"
                  type="tel"
                  inputMode="tel"
                  placeholder="Facoltativo — serve per conferme e promemoria"
                  value={newClient.phone}
                  onChange={e => setNewClient(n => n && ({ ...n, phone: e.target.value }))}
                />
              </div>

              {/* Un doppione si evita qui o si unisce a mano dopo. Non si
                  blocca: due sorelle possono avere lo stesso numero di casa. */}
              {samePhone.length > 0 && (
                <div className="text-[13px] text-foreground bg-primary/[0.08] border-l-2 border-primary px-3 py-2 space-y-1">
                  <p>Con questo numero c'è già:</p>
                  {samePhone.map(c => (
                    <div key={c.id} className="flex items-center justify-between gap-2">
                      <span>{c.first_name} {c.last_name}</span>
                      <button
                        type="button"
                        className="text-primary-dark hover:underline"
                        onClick={() => { setSelectedClientId(c.id); setNewClient(null) }}
                      >
                        Usa questa
                      </button>
                    </div>
                  ))}
                </div>
              )}

              {createClientMut.isError && (
                <p className="text-[13px] text-danger">{errorText(createClientMut.error)}</p>
              )}

              <button
                type="button"
                className="btn-secondary w-full disabled:opacity-50"
                disabled={!newClient.first_name.trim() || !newClient.last_name.trim() || createClientMut.isPending}
                onClick={() => createClientMut.mutate({
                  first_name: newClient.first_name.trim(),
                  last_name: newClient.last_name.trim(),
                  phone: newClient.phone.trim() || null,
                })}
              >
                {createClientMut.isPending ? 'Salvataggio…' : 'Aggiungi e seleziona'}
              </button>
            </div>
          )}

          {/* Collaborator */}
          <div>
            <label className="label block mb-1">Collaboratore</label>
            <select
              className="input"
              value={selectedCollabId}
              onChange={e => setSelectedCollabId(Number(e.target.value))}
            >
              {collaborators.map(c => (
                <option key={c.id} value={c.id}>{c.first_name} {c.last_name}</option>
              ))}
            </select>
          </div>

          {/* Date picker */}
          <div>
            <label className="label block mb-1">Data</label>
            <CalendarioMese
              scelto={selectedDate}
              onScegli={setSelectedDate}
              disabilitato={isClosedDay}
            />
          </div>

          {/* Clock time picker */}
          <div>
            <label className="label block mb-1">Ora</label>
            <div className="border border-border p-4 flex flex-col items-center gap-3">
              {/* Selected time display */}
              <div className="text-2xl font-semibold tabular-nums text-primary">
                {String(Number(hours)).padStart(2,'0')}:{String(minutes) === '0' ? '00' : '30'}
              </div>
              {/* Clock face */}
              <div className="relative w-48 h-48">
                {/* Background circle */}
                <div className="absolute inset-0 border border-border bg-muted/20" />
                {/* SVG hand */}
                <svg className="absolute inset-0 w-full h-full pointer-events-none">
                  {(() => {
                    const idx = Number(hours) - primaOra
                    const angle = (idx * passo - 90) * (Math.PI / 180)
                    const x2 = 96 + 54 * Math.cos(angle)
                    const y2 = 96 + 54 * Math.sin(angle)
                    return (
                      <>
                        <line x1={96} y1={96} x2={x2} y2={y2} stroke="var(--color-primary,#c9a84c)" strokeWidth="2" strokeLinecap="round" />
                        <circle cx={96} cy={96} r={3} fill="var(--color-primary,#c9a84c)" />
                        <circle cx={x2} cy={y2} r={4} fill="var(--color-primary,#c9a84c)" />
                      </>
                    )
                  })()}
                </svg>
                {/* Hour buttons */}
                {ore.map((h, i) => {
                  const angle = (i * passo - 90) * (Math.PI / 180)
                  const x = 96 + 72 * Math.cos(angle)
                  const y = 96 + 72 * Math.sin(angle)
                  const sel = Number(hours) === h
                  const tardi = h >= CLOSE_HOUR
                  return (
                    <button
                      key={h}
                      type="button"
                      onClick={() => setHours(String(h))}
                      className={clsx(
                        'absolute w-8 h-8  text-xs font-medium transition-colors flex items-center justify-center',
                        sel ? 'bg-primary text-white shadow-sm'
                          : tardi ? 'hover:bg-foreground/[0.05] text-ink-3 border border-dashed border-ink-3/60'
                          : 'hover:bg-foreground/[0.05] text-foreground'
                      )}
                      style={{ left: x - 16, top: y - 16 }}
                      title={tardi ? 'Oltre chiusura: solo su prenotazione del salone' : undefined}
                    >
                      {String(h).padStart(2,'0')}
                    </button>
                  )
                })}
              </div>
              {/* Minute toggle */}
              <div className="flex gap-2 w-full">
                {([['0', ':00'], ['30', ':30']] as const).map(([v, label]) => (
                  <button
                    key={v}
                    type="button"
                    onClick={() => setMinutes(v)}
                    className={clsx(
                      'flex-1 py-2  text-sm font-medium border transition-colors',
                      minutes === v ? 'bg-primary text-white border-primary' : 'border-border hover:bg-foreground/[0.05]'
                    )}
                  >
                    {label}
                  </button>
                ))}
              </div>
            </div>
          </div>

          {/* Services */}
          <div>
            <label className="label block mb-1">Servizi</label>
            {!servicesData && !serviziQ.isLoading && <NonCaricato compatto query={serviziQ} />}
            <div className="grid grid-cols-2 gap-2 max-h-40 overflow-y-auto">
              {services.map(s => (
                <label key={s.id} className="flex items-center gap-2 text-sm cursor-pointer">
                  <input
                    type="checkbox"
                    checked={selectedServiceIds.includes(s.id)}
                    onChange={e => {
                      if (e.target.checked) setSelectedServiceIds(prev => [...prev, s.id])
                      else setSelectedServiceIds(prev => prev.filter(id => id !== s.id))
                    }}
                  />
                  <span>{s.name}</span>
                  <span className="text-muted-foreground text-xs">€{s.price} · {s.duration_slots * 30}min</span>
                </label>
              ))}
            </div>
            {totalSlots > 0 && (
              <p className="text-xs text-muted-foreground mt-1">
                Durata totale: {totalSlots * 30} min
                {computedEnd && ` → Fine: ${format(parseISO(computedEnd), 'HH:mm')}`}
              </p>
            )}
            {/* Non blocca: la fascia dopo le 19 è proprio quella che il salone
                si tiene. Lo dice perché online non sarebbe stato possibile. */}
            {afterClosing && (
              <p className={clsx('text-xs mt-1', afterLate ? 'text-danger' : 'text-ink-2')}>
                {afterLate
                  ? `Finisce alle ${computedEnd.slice(11, 16)}, dopo le ${LATE_HOUR}:00: oltre anche la fascia del salone, nel calendario non si vedrebbe per intero.`
                  : `Oltre la chiusura delle ${CLOSE_HOUR}:00 — fascia prenotabile solo dal salone.`}
              </p>
            )}
          </div>

          {/* Notes */}
          <div>
            <label className="label block mb-1">Note (opzionale)</label>
            <textarea className="input" rows={2} value={notes} onChange={e => setNotes(e.target.value)} />
          </div>

          {giaPreso && (
            <div role="alert" className="border border-primary/50 bg-primary/10 p-3 text-sm text-primary space-y-2">
              <p className="font-medium">⚠ {errorText(createMut.error)} Vuoi procedere comunque?</p>
              <div className="flex gap-2">
                <button type="button" onClick={() => createMut.reset()} className="flex-1 btn-secondary text-sm py-1">
                  Annulla
                </button>
                <button
                  type="button"
                  onClick={() => doCreate(true)}
                  className="flex-1 bg-primary hover:bg-primary text-white text-sm py-1 font-medium transition-colors"
                >
                  Sì, crea comunque
                </button>
              </div>
            </div>
          )}

          {confirmClosed && !giaPreso && (
            <div className="border border-primary/50 bg-primary/10 p-3 text-sm text-primary space-y-2">
              <p className="font-medium">
                {permitOverlap && !isClosedDay(selectedDate)
                  ? `⚠ L'orario cade in un'assenza del collaboratore (${permitOverlap.start_time!.slice(0, 5)}–${permitOverlap.end_time!.slice(0, 5)}). Vuoi procedere comunque?`
                  : salonChiuso && !isAdmin
                    ? '⚠ Il salone è chiuso in questa data: solo un admin può prenotarla.'
                    : assenzaIntera && !giornoDiChiusura(selectedDate)
                      ? `⚠ ${selectedCollab?.first_name ?? 'Il collaboratore'} è in assenza quel giorno (${(ABSENCE_TYPE_LABEL[assenzaIntera.type] ?? 'Assenza').toLowerCase()}). Vuoi procedere comunque?`
                      : '⚠ Il salone è chiuso in questa data. Vuoi procedere comunque?'}
              </p>
              <div className="flex gap-2">
                <button
                  type="button"
                  onClick={() => setConfirmClosed(false)}
                  className="flex-1 btn-secondary text-sm py-1"
                >
                  Annulla
                </button>
                {!(salonChiuso && !isAdmin) && <button
                  type="button"
                  onClick={() => doCreate(false)}
                  disabled={createMut.isPending}
                  className="flex-1 bg-primary hover:bg-primary text-white text-sm py-1 font-medium transition-colors disabled:opacity-60"
                >
                  {createMut.isPending ? 'Salvataggio...' : 'Sì, crea comunque'}
                </button>}
              </div>
            </div>
          )}

          {createMut.isError && !giaPreso && (
            <p className="text-sm text-danger">{errorText(createMut.error)}</p>
          )}

          {!confirmClosed && !giaPreso && (
            <div className="flex justify-end gap-2 pt-2">
              <button type="button" onClick={onClose} className="btn-secondary text-sm py-1.5">Annulla</button>
              <button
                type="submit"
                disabled={!selectedClientId || !startTime || selectedServiceIds.length === 0 || createMut.isPending}
                className="btn-primary text-sm py-1.5 disabled:opacity-60"
              >
                {createMut.isPending ? 'Salvataggio...' : 'Crea appuntamento'}
              </button>
            </div>
          )}
        </form>
      </div>
    </div>
  )
}

function Row({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex gap-2">
      <span className="text-xs text-muted-foreground w-24 flex-shrink-0">{label}:</span>
      <span className="text-sm font-medium text-foreground">{value}</span>
    </div>
  )
}
