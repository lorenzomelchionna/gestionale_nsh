import { useState } from 'react'
import { useQuery, useMutation, useQueryClient, type UseQueryResult } from '@tanstack/react-query'
import { Plus, Check, Edit, Trash2, ChevronLeft, ChevronRight } from 'lucide-react'
import {
  getCollaborators, createCollaborator, updateCollaborator, reorderCollaborators,
  updateCollaboratorSchedule, updateCollaboratorServices, getServices,
  getAbsences, createAbsence, deleteAbsence,
  getExtraWorkDays, createExtraWorkDay, deleteExtraWorkDay,
} from '@/services/api'
import type { Collaborator, CollaboratorSchedule, Absence, AbsenceType, ExtraWorkDay, PaginatedResponse, Service } from '@/types'
import Sheet from '@/components/ui/Sheet'
import Conferma from '@/components/admin/Conferma'
import { motivoErrore, testoErrore } from '@/utils/errori'
import { Errore, NonCaricato, PageHeader, SkeletonList } from '@/components/ui'
import { Toggle } from './ServicesPage'
import clsx from 'clsx'

const DAYS = ['Lun', 'Mar', 'Mer', 'Gio', 'Ven', 'Sab', 'Dom']

/* The shared .input is cut for a full-page form; everything inside a
   collaborator card sits in ruled rows, so the fields take the same well at
   row height instead. */
const FIELD =
  'w-full border border-border bg-field px-2 py-1.5 text-[13px] text-foreground ' +
  'transition-colors focus:outline-none focus:border-primary'

/* Same well, sized for the two hours that close a timetable row. */
const TIME_FIELD =
  'border border-border bg-field px-1.5 py-1 text-[13px] tabular-nums text-foreground ' +
  'transition-colors focus:outline-none focus:border-primary'

const ABSENCE_TYPE_LABELS: Record<AbsenceType, string> = {
  ferie:    'Ferie',
  permesso: 'Permesso',
  malattia: 'Malattia',
  altro:    'Altro',
}

/**
 * A tick box with the ledger's own edge: square, hairline, filled gold when
 * set — the same treatment classical.css gives its radio.
 *
 * It stays a real `<input type="checkbox">` under the paint, so the label
 * association, the keyboard and the screen reader all keep working; only the
 * native rendering is replaced, because on macOS it comes out rounded.
 */
function SquareCheck(props: React.InputHTMLAttributes<HTMLInputElement>) {
  return (
    <input
      type="checkbox"
      className="w-4 h-4 shrink-0 cursor-pointer appearance-none border border-border bg-field transition-colors checked:border-primary checked:bg-primary checked:shadow-[inset_0_0_0_2px_hsl(var(--surface))]"
      {...props}
    />
  )
}

export default function CollaboratorsPage() {
  const qc = useQueryClient()
  const [selected, setSelected] = useState<Collaborator | null>(null)
  const [showForm, setShowForm] = useState(false)

  const elenco = useQuery({
    queryKey: ['collaborators'],
    queryFn: () => getCollaborators(),
  })
  const { data, isLoading } = elenco

  const serviziQ = useQuery({
    queryKey: ['services', 'attivi'],
    queryFn: () => getServices({ active_only: true }),
  })

  const inv = () => {
    qc.invalidateQueries({ queryKey: ['collaborators'] })
    // Il calendario legge colonne e orari sotto una chiave sua.
    qc.invalidateQueries({ queryKey: ['collaborators-active'] })
  }

  const createMut = useMutation({ mutationFn: createCollaborator, onSuccess: () => { inv(); setShowForm(false) } })
  const updateMut = useMutation({
    mutationFn: ({ id, data, comunque }: { id: number; data: Partial<Collaborator>; comunque?: boolean }) =>
      updateCollaborator(id, data, comunque),
    onSuccess: () => {
      inv()
      setShowForm(false)
    },
  })
  const erroreForm = selected ? updateMut.error : createMut.error
  const restano = updateMut.isError && motivoErrore(updateMut.error) === 'appuntamenti_futuri'
  const orderMut = useMutation({
    mutationFn: reorderCollaborators,
    // On failure too: a refusal means this page's list is out of date, and
    // refreshing it is what makes the next click work.
    onSettled: inv,
  })

  const collaborators = data?.items ?? []

  // Only active collaborators have a column. The server wants every id, so
  // the inactive ones follow at the end — where a new one would land too.
  const attivi = collaborators.filter(c => c.is_active)
  const move = (index: number, delta: -1 | 1) => {
    const ids = attivi.map(c => c.id)
    const target = index + delta
    ;[ids[index], ids[target]] = [ids[target], ids[index]]
    orderMut.mutate([...ids, ...collaborators.filter(c => !c.is_active).map(c => c.id)])
  }

  return (
    <div className="space-y-5">
      <PageHeader
        title="Collaboratori"
        action={
          <button onClick={() => { setSelected(null); setShowForm(true) }} className="btn-primary">
            <Plus className="w-4 h-4" /> Nuovo
          </button>
        }
      />

      {attivi.length > 1 && (
        <div className="panel px-3.5 py-2.5 flex flex-wrap items-center gap-x-3 gap-y-2">
          <span className="font-heading text-[11px] uppercase tracking-[0.08em] text-ink-3">
            Ordine nel calendario
          </span>
          {attivi.map((c, i) => (
            <div
              key={c.id}
              className="flex items-center border border-border"
              style={{ borderLeft: `3px solid ${c.color}` }}
            >
              <button
                onClick={() => move(i, -1)}
                disabled={i === 0 || orderMut.isPending}
                className="btn-icon !w-8 !h-8 disabled:opacity-30"
                aria-label={`Sposta ${c.first_name} più a sinistra`}
              >
                <ChevronLeft className="w-4 h-4" />
              </button>
              <span className="px-1.5 text-sm text-foreground">{c.first_name}</span>
              <button
                onClick={() => move(i, 1)}
                disabled={i === attivi.length - 1 || orderMut.isPending}
                className="btn-icon !w-8 !h-8 disabled:opacity-30"
                aria-label={`Sposta ${c.first_name} più a destra`}
              >
                <ChevronRight className="w-4 h-4" />
              </button>
            </div>
          ))}
        </div>
      )}

      {orderMut.isError && (
        <Errore>{testoErrore(orderMut.error, "Non è stato possibile cambiare l'ordine.")}</Errore>
      )}

      {isLoading && <SkeletonList rows={3} />}
      {!data && !isLoading && <NonCaricato query={elenco} />}

      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
        {collaborators.map(c => (
          <CollaboratorCard
            key={c.id}
            collaborator={c}
            serviziQ={serviziQ}
            onEdit={() => { setSelected(c); setShowForm(true) }}
            onSaved={inv}
          />
        ))}
      </div>

      {showForm && (
        <CollaboratorFormModal
          collaborator={selected ?? undefined}
          onClose={() => { setShowForm(false); updateMut.reset(); createMut.reset() }}
          onSave={(data) => selected
            ? updateMut.mutate({ id: selected.id, data })
            : createMut.mutate(data)
          }
          loading={createMut.isPending || updateMut.isPending}
          errore={erroreForm && !restano
            ? testoErrore(erroreForm, 'Salvataggio non riuscito.') : null}
        />
      )}

      {/* Resta montata durante il secondo invio: `isError` si spegne appena
          parte, e sparirebbe prima di sapere com'è andata. */}
      {(restano || (updateMut.isPending && updateMut.variables.comunque)) && (
        <Conferma
          titolo="Disattivare lo stesso?"
          azione="Disattiva"
          inCorso={updateMut.isPending}
          onConferma={() => {
            const v = updateMut.variables
            if (v) updateMut.mutate({ ...v, comunque: true })
          }}
          onClose={() => updateMut.reset()}
        >
          {restano && <p>{testoErrore(updateMut.error, '')}</p>}
          <p>
            Le clienti non vengono avvisate. Gli appuntamenti restano nel calendario, nella
            sua colonna, finché non li sposti a qualcun altro o li annulli.
          </p>
        </Conferma>
      )}
    </div>
  )
}

type Fascia = { start: string; end: string }
const GIORNATA: Fascia = { start: '08:00', end: '19:00' }

/** I sette giorni con le loro fasce, come sono sul server: chi fa la pausa
    pranzo ne ha due, un giorno senza fasce è di riposo. */
const turniDi = (schedules: CollaboratorSchedule[]): Fascia[][] =>
  DAYS.map((_, giorno) => schedules
    .flatMap(s => s.day_of_week === giorno && s.is_working && s.start_time && s.end_time
      ? [{ start: s.start_time.slice(0, 5), end: s.end_time.slice(0, 5) }] : [])
    .sort((a, b) => a.start.localeCompare(b.start)))

/** La stessa giornata spezzata a pranzo, se ci sta; se no una fascia vuota
    dopo, da riempire. */
const conPausa = (f: Fascia): Fascia[] =>
  f.start < '13:00' && f.end > '14:00'
    ? [{ start: f.start, end: '13:00' }, { start: '14:00', end: f.end }]
    : [f, { start: f.end, end: '' }]

/** Toglie l'ultima pausa: la fascia prima arriva fino a dove finiva l'altra. */
const senzaPausa = (fasce: Fascia[]): Fascia[] => {
  const [prima, dopo] = fasce.slice(-2)
  return [...fasce.slice(0, -2), { start: prima.start, end: dopo.end || prima.end }]
}

/** Stringhe «HH:mm»: il confronto testuale le ordina. */
const fasceValide = (fasce: Fascia[]) =>
  fasce.every((f, i) => f.start < f.end && (i === 0 || fasce[i - 1].end <= f.start))

/** «Salvato» o perché no, sotto il pulsante della scheda. */
function Esito({ mut, predefinito }: {
  mut: { isSuccess: boolean; error: unknown }
  predefinito: string
}) {
  if (mut.error) return <div className="mt-2"><Errore>{testoErrore(mut.error, predefinito)}</Errore></div>
  if (!mut.isSuccess) return null
  return (
    <p role="status" className="flex items-center justify-center gap-1.5 text-[13px] text-primary-dark mt-2">
      <Check className="w-4 h-4" /> Salvato
    </p>
  )
}

function CollaboratorCard({ collaborator: c, serviziQ, onEdit, onSaved }: {
  collaborator: Collaborator
  serviziQ: UseQueryResult<PaginatedResponse<Service>>
  onEdit: () => void
  onSaved: () => void
}) {
  const [tab, setTab] = useState<'info' | 'schedule' | 'services' | 'vacations' | 'extra'>('info')
  const [turni, setTurni] = useState(() => turniDi(c.schedules))
  const [selectedServices, setSelectedServices] = useState<number[]>(c.service_ids)
  const services = serviziQ.data?.items ?? []

  const orariMut = useMutation({
    mutationFn: (s: Partial<CollaboratorSchedule>[]) => updateCollaboratorSchedule(c.id, s),
    onSuccess: onSaved,
  })
  const serviziMut = useMutation({
    mutationFn: (ids: number[]) => updateCollaboratorServices(c.id, ids),
    onSuccess: onSaved,
  })

  // Toccando di nuovo gli orari l'esito di prima non vale più: «Salvato»
  // accanto a un orario non salvato direbbe il falso.
  const cambiaTurni = (f: (t: Fascia[][]) => Fascia[][]) => { orariMut.reset(); setTurni(f) }
  const cambiaFascia = (giorno: number, n: number, pezzo: Partial<Fascia>) =>
    cambiaTurni(t => t.map((fasce, g) => g === giorno
      ? fasce.map((f, i) => (i === n ? { ...f, ...pezzo } : f)) : fasce))
  const setFasce = (giorno: number, fasce: Fascia[]) =>
    cambiaTurni(t => t.map((prima, g) => (g === giorno ? fasce : prima)))
  const giornoSbagliato = turni.findIndex(f => !fasceValide(f))

  const saveSchedules = () => {
    orariMut.mutate(turni.flatMap((fasce, giorno): Partial<CollaboratorSchedule>[] =>
      fasce.length === 0
        ? [{ day_of_week: giorno, is_working: false }]
        : fasce.map(f => ({
            day_of_week: giorno, start_time: f.start, end_time: f.end, is_working: true,
          }))
    ))
  }

  // "Assenze", not "Ferie": the tab holds hourly permits and sick days too,
  // and a salon looking for where to put a break never thought to open "Ferie".
  const TAB_LABELS = { info: 'Info', schedule: 'Orari', services: 'Servizi', vacations: 'Assenze', extra: 'Straord.' }

  return (
    <div className="panel">
      {/* The colour is the one the calendar paints this collaborator with, so
          it stays on the card — as a rule down the edge and as the ground of a
          squared initials cell. */}
      <div className="band flex items-center gap-3 px-3.5 py-3" style={{ borderLeft: `4px solid ${c.color}` }}>
        <div
          className="w-9 h-9 border border-border flex items-center justify-center shrink-0 font-heading text-[13px] tracking-[0.06em] text-white"
          style={{ backgroundColor: c.color }}
        >
          {c.first_name[0]}{c.last_name[0]}
        </div>
        <div className="flex-1 min-w-0">
          <p className="font-heading text-[15px] tracking-[0.03em] text-foreground truncate">
            {c.first_name} {c.last_name}
          </p>
          <p className="text-xs text-ink-3 truncate">{c.email ?? c.phone ?? '–'}</p>
        </div>
        <div className="flex items-center gap-1.5">
          {/* Only whether they still work here. Being pickable in the public
              flow is a setting, not a state worth reporting on every card —
              it lives in the edit form, where it can be changed. */}
          {!c.is_active && (
            <span className="status-badge border border-border text-ink-3">inattivo</span>
          )}
          <button onClick={onEdit} className="btn-icon !w-9 !h-9 -mr-1.5">
            <Edit className="w-4 h-4" />
          </button>
        </div>
      </div>

      {/* Tabs — a rule under the live section, the way a register marks the
          page it is open at. */}
      <div className="flex border-b border-rule">
        {(['info', 'schedule', 'services', 'vacations', 'extra'] as const).map(t => (
          <button
            key={t}
            onClick={() => setTab(t)}
            className={clsx(
              // Tight on purpose: five labels share a 237px card at 1024px
              // (three columns, a tablet in landscape), and wider spacing
              // pushed the last one off the edge.
              'flex-1 px-0.5 py-2 -mb-px border-b-2 transition-colors whitespace-nowrap',
              'font-heading text-[11px] uppercase tracking-[0.03em]',
              tab === t
                ? 'border-primary text-foreground'
                : 'border-transparent text-ink-3 hover:text-foreground'
            )}
          >
            {TAB_LABELS[t]}
          </button>
        ))}
      </div>

      <div className="p-3.5">
        {tab === 'info' && (
          <div className="divide-y divide-rule-soft">
            <div className="flex items-baseline gap-3 py-1.5">
              <span className="kicker w-14 shrink-0">Tel:</span>
              <span className="text-[13px] text-ink-2 tabular-nums truncate">{c.phone ?? '–'}</span>
            </div>
            <div className="flex items-baseline gap-3 py-1.5">
              <span className="kicker w-14 shrink-0">Email:</span>
              <span className="text-[13px] text-ink-2 truncate">{c.email ?? '–'}</span>
            </div>
          </div>
        )}

        {/* The week as a timetable: one ruled line per day, the day named on
            the left and its hours closing the row on the right, so a glance
            down the column reads the shift pattern. */}
        {tab === 'schedule' && (
          <div>
            {c.schedules.length === 0 && (
              <p className="text-[13px] text-foreground border-l-2 border-primary bg-primary/[0.08] px-3 py-2.5 mb-3">
                Nessun orario impostato: finché non lo salvi, dal portale non si può
                prenotare con {c.first_name}.
              </p>
            )}
            <div className="divide-y divide-rule-soft border-y border-rule-soft">
              {DAYS.map((day, i) => (
                <div key={i} className="flex items-start gap-2.5 py-1.5">
                  <span className="flex items-center gap-2.5 h-8">
                    <SquareCheck
                      aria-label={`${day}: lavora`}
                      checked={turni[i].length > 0}
                      onChange={e => setFasce(i, e.target.checked ? [GIORNATA] : [])}
                    />
                    <span className="kicker w-8 shrink-0">{day}</span>
                  </span>
                  <div className="ml-auto space-y-1.5">
                    {turni[i].map((f, n) => (
                      <div key={n} className="flex items-center justify-end gap-1.5">
                        <input
                          type="time"
                          aria-label={`${day}, inizio${n > 0 ? ' dopo la pausa' : ''}`}
                          className={TIME_FIELD}
                          value={f.start}
                          onChange={e => cambiaFascia(i, n, { start: e.target.value })}
                        />
                        <span className="text-ink-3">–</span>
                        <input
                          type="time"
                          aria-label={`${day}, fine${n > 0 ? ' dopo la pausa' : ''}`}
                          className={TIME_FIELD}
                          value={f.end}
                          onChange={e => cambiaFascia(i, n, { end: e.target.value })}
                        />
                      </div>
                    ))}
                    {turni[i].length > 0 && (
                      <button
                        type="button"
                        onClick={() => setFasce(i, turni[i].length > 1 ? senzaPausa(turni[i]) : conPausa(turni[i][0]))}
                        className="block ml-auto text-[12px] text-primary-dark hover:underline"
                        aria-label={`${day}: ${turni[i].length > 1 ? 'togli la pausa' : 'aggiungi una pausa'}`}
                      >
                        {turni[i].length > 1 ? 'Togli la pausa' : '+ Pausa'}
                      </button>
                    )}
                    {/* A day off still gets its line, so the seven rows stay
                        aligned as a timetable rather than collapsing. */}
                    {turni[i].length === 0 && (
                      <span className="flex items-center h-8 text-[13px] text-ink-3">–</span>
                    )}
                  </div>
                </div>
              ))}
            </div>
            {giornoSbagliato >= 0 && (
              <p role="alert" className="text-[13px] text-danger mt-2">
                {DAYS[giornoSbagliato]}: ogni fascia deve finire dopo l'inizio e cominciare dopo la precedente.
              </p>
            )}
            <button onClick={saveSchedules} disabled={giornoSbagliato >= 0 || orariMut.isPending} className="disabled:opacity-50 btn-primary btn-sm w-full mt-3">
              {orariMut.isPending ? 'Salvataggio…' : 'Salva orari'}
            </button>
            <Esito mut={orariMut} predefinito="Orari non salvati. Riprova." />
          </div>
        )}

        {tab === 'services' && !serviziQ.data && (serviziQ.isLoading
          ? <p className="text-xs text-muted-foreground">Caricamento…</p>
          : <NonCaricato compatto query={serviziQ} />)}
        {tab === 'services' && serviziQ.data && (
          <div>
            <div className="divide-y divide-rule-soft border-y border-rule-soft">
              {services.map(s => (
                <label key={s.id} className="flex items-center gap-2.5 py-2 cursor-pointer">
                  <SquareCheck
                    checked={selectedServices.includes(s.id)}
                    onChange={e => {
                      const aggiungi = e.target.checked
                      serviziMut.reset()
                      setSelectedServices(prev =>
                        aggiungi ? [...prev, s.id] : prev.filter(id => id !== s.id))
                    }}
                  />
                  <span className="text-[13px] text-ink-2">{s.name}</span>
                </label>
              ))}
            </div>
            <button
              onClick={() => serviziMut.mutate(selectedServices)}
              disabled={serviziMut.isPending}
              className="btn-primary btn-sm w-full mt-3 disabled:opacity-50"
            >
              {serviziMut.isPending ? 'Salvataggio…' : 'Salva servizi'}
            </button>
            <Esito mut={serviziMut} predefinito="Servizi non salvati. Riprova." />
          </div>
        )}

        {tab === 'vacations' && (
          <VacationsTab collaboratorId={c.id} />
        )}

        {tab === 'extra' && (
          <ExtraDaysTab collaboratorId={c.id} />
        )}
      </div>
    </div>
  )
}

function VacationsTab({ collaboratorId }: { collaboratorId: number }) {
  const qc = useQueryClient()
  const [showForm, setShowForm] = useState(false)
  const [startDate, setStartDate] = useState('')
  const [endDate, setEndDate] = useState('')
  // Un permesso di due ore non è una giornata di ferie: finché questa resta
  // chiusa l'assenza è a giornata intera, cioè com'era prima.
  const [aOre, setAOre] = useState(false)
  const [startTime, setStartTime] = useState('09:00')
  const [endTime, setEndTime] = useState('13:00')
  const [type, setType] = useState<AbsenceType>('ferie')
  const [notes, setNotes] = useState('')

  const assenzeQ = useQuery({
    queryKey: ['absences', collaboratorId],
    queryFn: () => getAbsences(collaboratorId),
  })
  const { data: absences = [], isLoading } = assenzeQ

  // Anche il calendario, che disegna assenze e permessi di tutti.
  const inv = () => {
    qc.invalidateQueries({ queryKey: ['absences', collaboratorId] })
    qc.invalidateQueries({ queryKey: ['absences-range'] })
  }

  const createMut = useMutation({
    mutationFn: () => createAbsence({
      collaborator_id: collaboratorId,
      start_date: startDate,
      end_date: endDate,
      // Il server accetta entrambe le ore o nessuna: mandarne una sola
      // lascerebbe l'assenza senza un confine di fine.
      start_time: aOre ? startTime : null,
      end_time: aOre ? endTime : null,
      type,
      notes: notes || undefined,
    }),
    onSuccess: () => {
      inv()
      setShowForm(false)
      setStartDate('')
      setEndDate('')
      setAOre(false)
      setNotes('')
      setType('ferie')
    },
  })

  const deleteMut = useMutation({
    mutationFn: (id: number) => deleteAbsence(id),
    onSuccess: () => { inv(); setDaEliminare(null) },
  })
  const [daEliminare, setDaEliminare] = useState<Absence | null>(null)

  const rovesciata = startDate && endDate && endDate < startDate
    ? 'La fine viene prima dell\'inizio: controlla le date.'
    : aOre && startTime && endTime && endTime <= startTime
      ? 'L\'ora di fine deve venire dopo quella di inizio.' : ''

  const formatDate = (d: string) => {
    const [y, m, day] = d.split('-')
    return `${day}/${m}/${y}`
  }

  return (
    <div className="space-y-2">
      {isLoading && <p className="text-xs text-muted-foreground">Caricamento…</p>}

      {/* Lista assenze */}
      {!assenzeQ.data && !isLoading && <NonCaricato compatto query={assenzeQ} />}
      {assenzeQ.data?.length === 0 && (
        <p className="text-xs text-muted-foreground italic">Nessuna assenza registrata.</p>
      )}
      <div className="space-y-1.5">
        {absences.map(a => (
          <div key={a.id} className="flex items-center justify-between bg-muted rounded px-2 py-1.5 text-xs">
            <div>
              <span className="font-medium">{ABSENCE_TYPE_LABELS[a.type]}</span>
              <span className="text-muted-foreground ml-1.5">
                {formatDate(a.start_date)} – {formatDate(a.end_date)}
              </span>
              {/* Senza questo un permesso di due ore e una giornata intera
                  sono indistinguibili in elenco. */}
              {a.start_time && a.end_time && (
                <span className="text-muted-foreground ml-1.5 tabular-nums">
                  {a.start_time.slice(0, 5)}–{a.end_time.slice(0, 5)}
                </span>
              )}
              {a.notes && <span className="text-muted-foreground ml-1.5 italic">({a.notes})</span>}
            </div>
            <button
              onClick={() => { deleteMut.reset(); setDaEliminare(a) }}
              className="text-muted-foreground hover:text-danger ml-2"
              aria-label="Elimina"
            >
              <Trash2 className="w-3.5 h-3.5" />
            </button>
          </div>
        ))}
      </div>

      {daEliminare && (
        <Conferma
          titolo="Eliminare l'assenza?"
          azione="Elimina"
          inCorso={deleteMut.isPending}
          errore={deleteMut.isError ? testoErrore(deleteMut.error, 'Non eliminato. Riprova.') : null}
          onConferma={() => deleteMut.mutate(daEliminare.id)}
          onClose={() => setDaEliminare(null)}
        >
          <p>{ABSENCE_TYPE_LABELS[daEliminare.type]} · {formatDate(daEliminare.start_date)} – {formatDate(daEliminare.end_date)}</p>
        </Conferma>
      )}

      {/* Form nuova assenza */}
      {showForm ? (
        <div className="border border-border rounded p-2 space-y-2 mt-2">
          <div className="grid grid-cols-2 gap-2">
            <div>
              <label className="text-xs text-muted-foreground block mb-0.5">Dal</label>
              <input
                type="date"
                className="border border-border rounded px-1.5 py-1 text-xs w-full"
                value={startDate}
                onChange={e => setStartDate(e.target.value)}
              />
            </div>
            <div>
              <label className="text-xs text-muted-foreground block mb-0.5">Al</label>
              <input
                type="date"
                className="border border-border rounded px-1.5 py-1 text-xs w-full"
                value={endDate}
                onChange={e => setEndDate(e.target.value)}
              />
            </div>
          </div>
          {/* Solo alcune ore invece della giornata: un permesso, una visita. */}
          <label className="flex items-center gap-1.5 text-xs cursor-pointer">
            <input
              type="checkbox"
              checked={aOre}
              onChange={e => setAOre(e.target.checked)}
            />
            <span>Solo alcune ore</span>
          </label>
          {aOre && (
            <div className="grid grid-cols-2 gap-2">
              <div>
                <label className="text-xs text-muted-foreground block mb-0.5">Dalle</label>
                <input
                  type="time"
                  step={1800}
                  className="border border-border rounded px-1.5 py-1 text-xs w-full"
                  value={startTime}
                  onChange={e => setStartTime(e.target.value)}
                />
              </div>
              <div>
                <label className="text-xs text-muted-foreground block mb-0.5">Alle</label>
                <input
                  type="time"
                  step={1800}
                  className="border border-border rounded px-1.5 py-1 text-xs w-full"
                  value={endTime}
                  onChange={e => setEndTime(e.target.value)}
                />
              </div>
              <p className="col-span-2 text-[11px] text-muted-foreground">
                Se l'intervallo copre più giorni, la fascia vale per ognuno.
              </p>
            </div>
          )}
          <div>
            <label className="text-xs text-muted-foreground block mb-0.5">Tipo</label>
            <select
              className="border border-border rounded px-1.5 py-1 text-xs w-full"
              value={type}
              onChange={e => setType(e.target.value as AbsenceType)}
            >
              {(Object.entries(ABSENCE_TYPE_LABELS) as [AbsenceType, string][]).map(([v, l]) => (
                <option key={v} value={v}>{l}</option>
              ))}
            </select>
          </div>
          <div>
            <label className="text-xs text-muted-foreground block mb-0.5">Note (opzionale)</label>
            <input
              type="text"
              className="border border-border rounded px-1.5 py-1 text-xs w-full"
              value={notes}
              onChange={e => setNotes(e.target.value)}
              placeholder="es. ferie estive"
            />
          </div>
          {rovesciata && <Errore>{rovesciata}</Errore>}
          {createMut.isError && <Errore>{testoErrore(createMut.error, 'Assenza non salvata. Riprova.')}</Errore>}
          <div className="flex gap-1.5">
            <button
              className="btn-primary text-xs py-1 flex-1"
              disabled={!startDate || !endDate || !!rovesciata || createMut.isPending}
              onClick={() => createMut.mutate()}
            >
              {createMut.isPending ? '…' : 'Salva'}
            </button>
            <button
              className="btn-secondary text-xs py-1"
              onClick={() => { setShowForm(false); createMut.reset() }}
            >
              Annulla
            </button>
          </div>
        </div>
      ) : (
        <button
          className="btn-secondary text-xs py-1 w-full mt-1 flex items-center justify-center gap-1"
          onClick={() => setShowForm(true)}
        >
          <Plus className="w-3 h-3" /> Aggiungi assenza
        </button>
      )}
    </div>
  )
}

function ExtraDaysTab({ collaboratorId }: { collaboratorId: number }) {
  const qc = useQueryClient()
  const [showForm, setShowForm] = useState(false)
  const [date, setDate] = useState('')
  const [startTime, setStartTime] = useState('09:00')
  const [endTime, setEndTime] = useState('18:00')
  const [notes, setNotes] = useState('')

  const extraQ = useQuery({
    queryKey: ['extra-days', collaboratorId],
    queryFn: () => getExtraWorkDays(collaboratorId),
  })
  const { data: extraDays = [], isLoading } = extraQ

  // Anche il calendario: è da lì che un giorno straordinario si vede, e
  // senza questo lo mostrerebbe solo dopo aver ricaricato la pagina.
  const inv = () => {
    qc.invalidateQueries({ queryKey: ['extra-days', collaboratorId] })
    qc.invalidateQueries({ queryKey: ['extra-days-range'] })
  }

  const createMut = useMutation({
    mutationFn: () => createExtraWorkDay({
      collaborator_id: collaboratorId,
      date,
      start_time: startTime,
      end_time: endTime,
      notes: notes || undefined,
    }),
    onSuccess: () => {
      inv()
      setShowForm(false)
      setDate('')
      setStartTime('09:00')
      setEndTime('18:00')
      setNotes('')
    },
  })

  const deleteMut = useMutation({
    mutationFn: (id: number) => deleteExtraWorkDay(id),
    onSuccess: () => { inv(); setDaEliminare(null) },
  })
  const [daEliminare, setDaEliminare] = useState<ExtraWorkDay | null>(null)

  const rovesciata = startTime && endTime && endTime <= startTime
    ? 'L\'ora di fine deve venire dopo quella di inizio.' : ''

  const formatDate = (d: string) => {
    const [y, m, day] = d.split('-')
    return `${day}/${m}/${y}`
  }

  return (
    <div className="space-y-2">
      {isLoading && <p className="text-xs text-muted-foreground">Caricamento…</p>}

      {!extraQ.data && !isLoading && <NonCaricato compatto query={extraQ} />}
      {extraQ.data?.length === 0 && (
        <p className="text-xs text-muted-foreground italic">Nessun giorno straordinario registrato.</p>
      )}

      <div className="space-y-1.5">
        {extraDays.map(e => (
          <div key={e.id} className="flex items-center justify-between bg-muted rounded px-2 py-1.5 text-xs">
            <div>
              <span className="font-medium">{formatDate(e.date)}</span>
              <span className="text-muted-foreground ml-1.5">
                {e.start_time.slice(0, 5)} – {e.end_time.slice(0, 5)}
              </span>
              {e.notes && <span className="text-muted-foreground ml-1.5 italic">({e.notes})</span>}
            </div>
            <button
              onClick={() => { deleteMut.reset(); setDaEliminare(e) }}
              className="text-muted-foreground hover:text-danger ml-2"
              aria-label="Elimina"
            >
              <Trash2 className="w-3.5 h-3.5" />
            </button>
          </div>
        ))}
      </div>

      {daEliminare && (
        <Conferma
          titolo="Eliminare il giorno straordinario?"
          azione="Elimina"
          inCorso={deleteMut.isPending}
          errore={deleteMut.isError ? testoErrore(deleteMut.error, 'Non eliminato. Riprova.') : null}
          onConferma={() => deleteMut.mutate(daEliminare.id)}
          onClose={() => setDaEliminare(null)}
        >
          <p>{formatDate(daEliminare.date)} · {daEliminare.start_time.slice(0, 5)} – {daEliminare.end_time.slice(0, 5)}</p>
        </Conferma>
      )}

      {showForm ? (
        <div className="border border-border rounded p-2 space-y-2 mt-2">
          <div>
            <label className="text-xs text-muted-foreground block mb-0.5">Data</label>
            <input
              type="date"
              className="border border-border rounded px-1.5 py-1 text-xs w-full"
              value={date}
              onChange={e => setDate(e.target.value)}
            />
          </div>
          <div className="grid grid-cols-2 gap-2">
            <div>
              <label className="text-xs text-muted-foreground block mb-0.5">Dalle</label>
              <input
                type="time"
                className="border border-border rounded px-1.5 py-1 text-xs w-full"
                value={startTime}
                onChange={e => setStartTime(e.target.value)}
              />
            </div>
            <div>
              <label className="text-xs text-muted-foreground block mb-0.5">Alle</label>
              <input
                type="time"
                className="border border-border rounded px-1.5 py-1 text-xs w-full"
                value={endTime}
                onChange={e => setEndTime(e.target.value)}
              />
            </div>
          </div>
          <div>
            <label className="text-xs text-muted-foreground block mb-0.5">Note (opzionale)</label>
            <input
              type="text"
              className="border border-border rounded px-1.5 py-1 text-xs w-full"
              value={notes}
              onChange={e => setNotes(e.target.value)}
              placeholder="es. apertura straordinaria"
            />
          </div>
          {rovesciata && <Errore>{rovesciata}</Errore>}
          {createMut.isError && <Errore>{testoErrore(createMut.error, 'Giorno non salvato. Riprova.')}</Errore>}
          <div className="flex gap-1.5">
            <button
              className="btn-primary text-xs py-1 flex-1"
              disabled={!date || !startTime || !endTime || !!rovesciata || createMut.isPending}
              onClick={() => createMut.mutate()}
            >
              {createMut.isPending ? '…' : 'Salva'}
            </button>
            <button
              className="btn-secondary text-xs py-1"
              onClick={() => { setShowForm(false); createMut.reset() }}
            >
              Annulla
            </button>
          </div>
        </div>
      ) : (
        <button
          className="btn-secondary text-xs py-1 w-full mt-1 flex items-center justify-center gap-1"
          onClick={() => setShowForm(true)}
        >
          <Plus className="w-3 h-3" /> Aggiungi giorno straordinario
        </button>
      )}
    </div>
  )
}

function CollaboratorFormModal({ collaborator, onClose, onSave, loading, errore }: {
  collaborator?: Collaborator
  onClose: () => void
  onSave: (data: Partial<Collaborator>) => void
  loading: boolean
  errore: string | null
}) {
  const [form, setForm] = useState({
    first_name: collaborator?.first_name ?? '',
    last_name: collaborator?.last_name ?? '',
    phone: collaborator?.phone ?? '',
    email: collaborator?.email ?? '',
    color: collaborator?.color ?? '#C8A96E',
    visible_online: collaborator?.visible_online ?? true,
    is_active: collaborator?.is_active ?? true,
  })

  return (
    <Sheet
      onClose={onClose}
      title={collaborator ? 'Modifica collaboratore' : 'Nuovo collaboratore'}
      footer={
        <>
          <button type="button" onClick={onClose} className="btn-secondary btn-sm">Annulla</button>
          <button type="submit" form="collab-form" disabled={loading} className="btn-primary btn-sm">
            {loading ? 'Salvataggio...' : 'Salva'}
          </button>
        </>
      }
    >
      <form
        id="collab-form"
        onSubmit={(e) => {
          e.preventDefault()
          // Vuoto non è un indirizzo: il server lo rifiuta, e senza email non si
          // riusciva a creare nessuno.
          onSave({ ...form, email: form.email.trim() || null, phone: form.phone.trim() || null })
        }}
        className="space-y-4"
      >
        <div className="grid grid-cols-2 gap-3">
          <div>
            <label className="label">Nome *</label>
            <input
              className="input" required autoCapitalize="words"
              value={form.first_name}
              onChange={e => setForm({ ...form, first_name: e.target.value })}
            />
          </div>
          <div>
            <label className="label">Cognome *</label>
            <input
              className="input" required autoCapitalize="words"
              value={form.last_name}
              onChange={e => setForm({ ...form, last_name: e.target.value })}
            />
          </div>
        </div>
        <div>
          <label className="label">Telefono</label>
          <input
            className="input" type="tel" inputMode="tel"
            value={form.phone}
            onChange={e => setForm({ ...form, phone: e.target.value })}
          />
        </div>
        <div>
          <label className="label">Email</label>
          <input
            className="input" type="email" inputMode="email" autoCapitalize="none"
            value={form.email}
            onChange={e => setForm({ ...form, email: e.target.value })}
          />
        </div>
        <div>
          <label className="label">Colore calendario</label>
          <div className="flex items-center gap-3">
            <input
              type="color"
              value={form.color}
              onChange={e => setForm({ ...form, color: e.target.value })}
              className="h-11 w-14 border border-border cursor-pointer bg-surface"
            />
            <span className="text-sm text-muted-foreground font-mono">{form.color}</span>
          </div>
        </div>

        <div className="space-y-2 pt-1">
          <Toggle
            label="Visibile online"
            description="Selezionabile dai clienti nel portale"
            checked={form.visible_online}
            onChange={v => setForm({ ...form, visible_online: v })}
          />
          <Toggle
            label="Attivo"
            checked={form.is_active}
            onChange={v => setForm({ ...form, is_active: v })}
          />
        </div>
        {errore && <p role="alert" className="text-sm text-danger">{errore}</p>}
      </form>
    </Sheet>
  )
}
