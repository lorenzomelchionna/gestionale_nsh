import { useState } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { getBookingConfig, getCollaborators, updateBookingConfig } from '@/services/api'
import { Check } from 'lucide-react'
import type { BookingConfig, ChiusuraSalone, Collaborator } from '@/types'
import ChiusureCalendario from '@/components/admin/ChiusureCalendario'
import { Errore, NonCaricato, PageHeader, SkeletonList } from '@/components/ui'
import { testoErrore } from '@/utils/errori'
import { impostazioniDa, soloCambiati, type Impostazioni } from '@/utils/impostazioni'
import { Toggle } from './ServicesPage'
import clsx from 'clsx'

const PLACEHOLDER_VARS = '{nome}, {data}, {ora}, {collaboratore}'

const DEFAULT_BOOKING_MSG =
  'Ciao {nome}! La tua prenotazione da New Style Hair è confermata per il {data} alle {ora} con {collaboratore}. A presto! 💇'
const DEFAULT_REMINDER_MSG =
  'Ciao {nome}! Ti ricordiamo il tuo appuntamento da New Style Hair il {data} alle {ora} con {collaboratore}. A presto! 💇'

const WEEKDAYS = [
  { label: 'Dom', value: 0 },
  { label: 'Lun', value: 1 },
  { label: 'Mar', value: 2 },
  { label: 'Mer', value: 3 },
  { label: 'Gio', value: 4 },
  { label: 'Ven', value: 5 },
  { label: 'Sab', value: 6 },
]

/** A titled sheet, the way the design lays out the settings sections. */
function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div className="panel">
      <div className="band px-5 py-3">
        <span className="kicker">{title}</span>
      </div>
      <div className="p-5 flex flex-col gap-4">{children}</div>
    </div>
  )
}

/** A field with the note that explains it — the note sits under, in the same
    faint ink the design gives every caption. */
function Field({ label, hint, children }: {
  label: string
  hint?: string
  children: React.ReactNode
}) {
  return (
    <div>
      <label className="label">{label}</label>
      {children}
      {hint && <p className="text-xs text-ink-3 mt-1.5">{hint}</p>}
    </div>
  )
}

/** Chi ha orari in un giorno che qui è segnato chiuso: online quel giorno
    si prenota lo stesso, perché contano gli orari di ognuno. */
const aperteLoStesso = (collaboratori: Collaborator[], chiusi: number[]) =>
  WEEKDAYS.filter(g => chiusi.includes(g.value)).flatMap(g => {
    // Qui la domenica è 0, negli orari dei collaboratori il lunedì è 0.
    const chi = collaboratori.filter(c => c.visible_online && c.schedules.some(
      s => s.is_working && (s.day_of_week + 1) % 7 === g.value))
    return chi.length ? [`${g.label} (${chi.map(c => c.first_name).join(', ')})`] : []
  })

/**
 * Il modulo si apre solo con la configurazione vera in mano. Prima partiva
 * dai valori di fabbrica: con un caricamento lento o fallito, un «Salva»
 * cancellava le chiusure e spegneva WhatsApp.
 */
export default function SettingsPage() {
  const configQ = useQuery({ queryKey: ['booking-config'], queryFn: getBookingConfig })

  if (configQ.data) return <ModuloImpostazioni config={configQ.data} />
  return (
    <div className="max-w-2xl space-y-5">
      <PageHeader title="Impostazioni" />
      {configQ.isLoading ? <SkeletonList rows={4} /> : <NonCaricato query={configQ} />}
    </div>
  )
}

function ModuloImpostazioni({ config }: { config: BookingConfig }) {
  const qc = useQueryClient()
  // Solo quello che si è toccato, sopra a quello che c'è sul server: così al
  // salvataggio partono i campi cambiati, e un aggiornamento in sottofondo
  // non cancella quello che si sta scrivendo.
  const [toccati, setToccati] = useState<Partial<Impostazioni>>({})
  const salvate = impostazioniDa(config)
  const form: Impostazioni = { ...salvate, ...toccati }
  const daSalvare = soloCambiati(salvate, form)
  const cambiato = Object.keys(daSalvare).length > 0

  const { data: collaboratori } = useQuery({
    queryKey: ['collaborators-active'],
    queryFn: () => getCollaborators({ active_only: true }),
  })
  const aperte = aperteLoStesso(collaboratori?.items ?? [], form.closed_weekdays)

  const updateMut = useMutation({
    mutationFn: updateBookingConfig,
    onSuccess: (nuova) => {
      qc.setQueryData(['booking-config'], nuova)
      qc.invalidateQueries({ queryKey: ['chiusure'] })
      setToccati({})
    },
  })

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault()
    if (cambiato) updateMut.mutate(daSalvare)
  }

  const set = <K extends keyof Impostazioni>(k: K, v: Impostazioni[K]) => {
    if (!updateMut.isPending) updateMut.reset()
    setToccati(prev => ({ ...prev, [k]: v }))
  }

  return (
    <div className="max-w-2xl">
      <PageHeader title="Impostazioni" />

      {/* One form across several sheets: the sections are subjects, not steps,
          so they save together. */}
      <form onSubmit={handleSubmit} className="flex flex-col gap-4 mt-5">
        <Section title="Prenotazione online">
          <Toggle
            label="Prenotazione online abilitata"
            description="I clienti possono prenotare dal portale pubblico"
            checked={form.is_enabled}
            onChange={v => set('is_enabled', v)}
          />

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            <Field label="Anticipo minimo (ore)" hint="Es: 2 = non prenotabile nelle prossime 2h">
              <input className="input tabular-nums" type="number" min="0" max="72"
                value={form.min_advance_hours}
                onChange={e => set('min_advance_hours', Number(e.target.value))} />
            </Field>
            <Field label="Anticipo massimo (giorni)" hint="Es: 30 = prenotabile fino a 30gg avanti">
              <input className="input tabular-nums" type="number" min="1" max="365"
                value={form.max_advance_days}
                onChange={e => set('max_advance_days', Number(e.target.value))} />
            </Field>
            <Field label="Preavviso cancellazione (ore)" hint="Es: 24 = cancellazione con 24h di anticipo">
              <input className="input tabular-nums" type="number" min="0" max="168"
                value={form.min_cancel_hours}
                onChange={e => set('min_cancel_hours', Number(e.target.value))} />
            </Field>
          </div>
        </Section>

        <Section title="Giorni di chiusura">
          {/* Seven squared cells: a closed day is struck out of the week the
              way it is struck out of the calendar. */}
          <div className="grid grid-cols-7 gap-px bg-rule-soft border border-border">
            {WEEKDAYS.map(({ label, value }) => {
              const closed = form.closed_weekdays.includes(value)
              return (
                <button
                  key={value}
                  type="button"
                  aria-pressed={closed}
                  onClick={() => set(
                    'closed_weekdays',
                    closed
                      ? form.closed_weekdays.filter(d => d !== value)
                      : [...form.closed_weekdays, value]
                  )}
                  className={clsx(
                    'py-3 font-heading text-[13px] uppercase tracking-[0.08em] transition-colors',
                    closed
                      ? 'bg-danger/[0.12] text-danger line-through'
                      : 'bg-surface text-ink-2 hover:bg-foreground/[0.05]'
                  )}
                >
                  {label}
                </button>
              )
            })}
          </div>
          <p className="text-xs text-ink-3">
            I giorni barrati sono chiusi nel calendario del salone. Online contano gli
            orari di ogni collaboratore, nella sua scheda «Orari».
          </p>
          {aperte.length > 0 && (
            <p className="text-[13px] text-foreground border-l-2 border-primary bg-primary/[0.08] px-3 py-2.5">
              Le clienti possono ancora prenotare online: {aperte.join(', ')}. Per chiudere
              davvero, togli quel giorno dagli orari in «Collaboratori».
            </p>
          )}
        </Section>

        <Section title="Chiusure per data">
          <ChiusureCalendario
            value={form.closed_dates}
            onChange={v => set('closed_dates', v)}
            closedWeekdays={form.closed_weekdays}
          />
        </Section>

        <Section title="Notifiche WhatsApp">
          <Toggle
            label="Abilita notifiche WhatsApp"
            description="Richiede credenziali Twilio nelle variabili d'ambiente"
            checked={form.whatsapp_enabled}
            onChange={v => set('whatsapp_enabled', v)}
          />

          {form.whatsapp_enabled && (
            <>
              <Field
                label="Anticipo reminder (ore)"
                hint="Es: 24 = messaggio inviato 24h prima dell'appuntamento"
              >
                <input className="input tabular-nums sm:w-40" type="number" min="1" max="168"
                  value={form.whatsapp_reminder_hours}
                  onChange={e => set('whatsapp_reminder_hours', Number(e.target.value))} />
              </Field>

              <p className="text-[13px] text-muted-foreground border-l-2 border-primary bg-primary/[0.08] px-3 py-2.5">
                Variabili disponibili nei messaggi:{' '}
                <code className="font-mono text-primary-dark">{PLACEHOLDER_VARS}</code>.
                Lasciando vuoto un messaggio si torna a quello predefinito. Se sul server
                è impostato un modello approvato da WhatsApp, parte il testo del modello.
              </p>

              <Field
                label="Messaggio conferma prenotazione"
                hint="Inviato subito quando l'appuntamento viene confermato"
              >
                <textarea
                  className="input min-h-[80px] resize-y text-sm"
                  placeholder={DEFAULT_BOOKING_MSG}
                  value={form.whatsapp_booking_message}
                  onChange={e => set('whatsapp_booking_message', e.target.value)}
                />
              </Field>

              <Field
                label="Messaggio reminder"
                hint={`Inviato ${form.whatsapp_reminder_hours}h prima dell'appuntamento`}
              >
                <textarea
                  className="input min-h-[80px] resize-y text-sm"
                  placeholder={DEFAULT_REMINDER_MSG}
                  value={form.whatsapp_reminder_message}
                  onChange={e => set('whatsapp_reminder_message', e.target.value)}
                />
              </Field>
            </>
          )}
        </Section>

        {updateMut.isError && (
          <Errore>
            {testoErrore(updateMut.error, 'Riprova fra un momento.')} Le modifiche non sono state salvate.
          </Errore>
        )}
        <div className="flex items-center gap-3">
          <button type="submit" disabled={!cambiato || updateMut.isPending} className="btn-primary disabled:opacity-50">
            {updateMut.isPending ? 'Salvataggio…' : 'Salva impostazioni'}
          </button>
          {updateMut.isSuccess && !cambiato && (
            <span role="status" className="flex items-center gap-1.5 text-sm text-primary-dark">
              <Check className="w-4 h-4" /> Salvato
            </span>
          )}
        </div>
      </form>

      {/* Server-side setup, kept apart from the form: it is not something the
          salon can change from here. */}
      <div className="panel mt-4">
        <div className="band px-5 py-3">
          <span className="kicker">Configurazione Twilio</span>
        </div>
        <div className="p-5 flex flex-col gap-3 text-[13px] text-muted-foreground">
          <p>Per abilitare WhatsApp imposta queste variabili d'ambiente sul server:</p>
          <ul className="font-mono text-xs text-primary-dark divide-y divide-rule-soft border-y border-rule-soft">
            <li className="py-2">TWILIO_ACCOUNT_SID</li>
            <li className="py-2">TWILIO_AUTH_TOKEN</li>
            <li className="py-2">TWILIO_WHATSAPP_FROM <span className="text-ink-3">(es. whatsapp:+14155238886)</span></li>
          </ul>
          <p className="note">
            In sviluppo senza credenziali i messaggi vengono scritti in console, non inviati.
          </p>
        </div>
      </div>
    </div>
  )
}
