import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { NonCaricato } from '@/components/ui'
import { format } from 'date-fns'
import { it } from 'date-fns/locale'
import { useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { X, Check } from 'lucide-react'
import {
  getMyAppointments, cancelMyAppointment, acceptAlternative, rejectAlternative,
  getMyWaitlist, leaveWaitlist, clientChangePassword,
} from '@/services/publicApi'
import clsx from 'clsx'
import CambiaPasswordSheet from '@/components/CambiaPasswordSheet'
import { MIN_PASSWORD } from '@/config/password'
import type { Appointment, WaitlistEntryWithNames } from '@/types'
import { TELEFONO } from '@/config/business'
import { adesso, parseISO } from '@/utils/ora'

const STATUS_LABELS: Record<string, string> = {
  pending: 'In attesa',
  confirmed: 'Confermato',
  rejected: 'Rifiutato',
  rescheduled: 'Proposta alternativa',
  completed: 'Completato',
  cancelled: 'Annullato',
}

/** Nello storico, quello che non è stato una visita. */
const NON_AVVENUTA: Record<string, string> = {
  pending: 'Mai confermata',
  rescheduled: 'Mai confermata',
  rejected: 'Non accettata',
  cancelled: 'Annullata',
}

/** Il messaggio del salone (`HTTPException.detail`), non un genericone: un
    rifiuto per preavviso insufficiente deve dire "24h di anticipo", non
    "errore" — è l'unica cosa che dice alla cliente cosa fare diversamente. */
function errorText(err: unknown): string {
  const detail = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) return 'Dati non validi: controlla i campi.'
  return 'Operazione non riuscita. Riprova.'
}

export default function BookingAccountPage() {
  // Signed-in state is guaranteed by RequireClient on the route; the old
  // in-render redirect also broke the rules-of-hooks order below it.
  const qc = useQueryClient()

  const appuntamentiQ = useQuery({
    queryKey: ['my-appointments'],
    queryFn: getMyAppointments,
  })

  const { data: appointments, isLoading } = appuntamentiQ

  const inv = () => qc.invalidateQueries({ queryKey: ['my-appointments'] })
  const cancelMut = useMutation({ mutationFn: cancelMyAppointment, onSuccess: inv })
  const acceptMut = useMutation({ mutationFn: acceptAlternative, onSuccess: inv })
  const rejectMut = useMutation({ mutationFn: rejectAlternative, onSuccess: inv })

  const attesaQ = useQuery({
    queryKey: ['my-waitlist'],
    queryFn: getMyWaitlist,
  })
  const { data: waitlist = [] } = attesaQ
  const invWaitlist = () => qc.invalidateQueries({ queryKey: ['my-waitlist'] })
  const leaveMut = useMutation({ mutationFn: leaveWaitlist, onSuccess: invWaitlist })

  const activeWaitlist = waitlist.filter(w => w.status === 'waiting' || w.status === 'notified')

  const navigate = useNavigate()
  const [cambiaPassword, setCambiaPassword] = useState(false)
  const now = adesso()
  // Le richieste di modifica (2026-10-13) si mostrano dentro l'appuntamento
  // che cambierebbero, non come una prenotazione in più: per la cliente è
  // ancora un appuntamento solo, con una domanda aperta.
  const modificheAperte = new Map<number, Appointment>()
  const modificheRifiutate = new Map<number, Appointment>()
  for (const a of appointments ?? []) {
    if (!a.replaces_appointment_id) continue
    if (a.status === 'pending') modificheAperte.set(a.replaces_appointment_id, a)
    if (a.status === 'rejected') {
      const prima = modificheRifiutate.get(a.replaces_appointment_id)
      if (!prima || prima.created_at < a.created_at) modificheRifiutate.set(a.replaces_appointment_id, a)
    }
  }
  const aperti = appointments?.filter(a =>
    ['pending', 'confirmed', 'rescheduled'].includes(a.status)
    // Una proposta vale per l'orario proposto, non per quello di prima.
    && parseISO((a.status === 'rescheduled' && a.alternative_time) || a.start_time) > now
    && !(a.status === 'pending' && a.replaces_appointment_id
         && appointments.some(o => o.id === a.replaces_appointment_id && o.status === 'confirmed'))
  ) ?? []
  const proposte = aperti.filter(a => a.status === 'rescheduled' && a.alternative_time)
  const upcoming = aperti.filter(a => a.status !== 'rescheduled')
  // Le richieste a cui il salone ha detto di no, finché il giorno non è
  // passato: prima sparivano senza una parola.
  const rifiutate = appointments?.filter(a =>
    a.status === 'rejected' && !a.replaces_appointment_id && parseISO(a.start_time) > now
  ) ?? []
  // Una modifica accettata prende il posto dell'appuntamento di prima, che
  // resta annullato: nello storico ne basta uno.
  const sostituiti = new Set((appointments ?? [])
    .filter(a => ['confirmed', 'completed'].includes(a.status))
    .map(a => a.replaces_appointment_id))
  const past = appointments?.filter(a =>
    !aperti.includes(a) && !rifiutate.includes(a) && !sostituiti.has(a.id)
    && !(a.replaces_appointment_id && !['confirmed', 'completed'].includes(a.status))
  ) ?? []

  return (
    <div className="flex flex-col gap-8">
      <div className="flex flex-col sm:flex-row sm:items-baseline sm:justify-between gap-3 border-b border-rule pb-3.5">
        <h1 className="text-title-lg text-foreground">Area personale</h1>
        <Link to="/booking/new" className="btn-accent btn-sm">
          Nuova prenotazione
        </Link>
      </div>

      {/* A proposed time is the one thing on this page that asks something of
          the client, so it leads and it is the only gold-edged panel. */}
      {proposte.map(a => (
        <div key={a.id} className="panel border-primary bg-primary/10 p-5 flex flex-col gap-2.5">
          <span className="kicker text-primary-dark">Nuovo orario proposto</span>
          <p className="font-heading text-[19px] leading-snug tracking-[0.03em] text-foreground first-letter:uppercase">
            {format(parseISO(a.alternative_time!), 'EEEE d MMMM', { locale: it })} alle{' '}
            <span className="tabular-nums">
              {format(parseISO(a.alternative_time!), 'HH:mm')}
            </span>
            {a.collaborator_name && `, con ${a.collaborator_name}`}
          </p>
          <div className="flex gap-2 mt-1">
            <button
              onClick={() => { rejectMut.reset(); acceptMut.mutate(a.id) }}
              disabled={acceptMut.isPending || rejectMut.isPending}
              className="btn-primary btn-sm flex-1"
            >
              <Check className="w-3.5 h-3.5" /> Accetta
            </button>
            <button
              onClick={() => { acceptMut.reset(); rejectMut.mutate(a.id) }}
              disabled={acceptMut.isPending || rejectMut.isPending}
              className="btn-danger-outline btn-sm flex-1"
            >
              <X className="w-3.5 h-3.5" /> Rifiuta
            </button>
          </div>
          {/* `.variables` e non solo `.isError`: la mutation è una sola,
              condivisa da ogni riga — senza questo confronto l'errore di
              una proposta comparirebbe sotto tutte le altre. */}
          {((acceptMut.isError && acceptMut.variables === a.id) ||
            (rejectMut.isError && rejectMut.variables === a.id)) && (
            <p role="alert" className="text-[13px] text-danger border-l-2 border-danger bg-danger/[0.08] px-3 py-2.5">
              {errorText(acceptMut.error ?? rejectMut.error)}
            </p>
          )}
        </div>
      ))}

      {rifiutate.map(a => (
        <div key={a.id} className="panel border-l-2 border-l-danger px-5 py-4 flex flex-col gap-1.5">
          <span className="kicker">Richiesta non accettata</span>
          <p className="text-sm text-foreground">
            Il salone non ha potuto confermare{' '}
            <strong className="font-medium">
              {format(parseISO(a.start_time), "EEEE d MMMM 'alle' HH:mm", { locale: it })}
            </strong>
            {a.service_names?.length ? ` (${a.service_names.join(' + ')})` : ''}.
          </p>
          {a.rejection_reason && (
            <p className="text-[13px] text-muted-foreground">Motivo: <em>{a.rejection_reason}</em></p>
          )}
          <Link to="/booking/new" className="self-start text-[13px] text-primary-dark hover:underline">
            Scegli un altro orario
          </Link>
        </div>
      ))}

      <section className="flex flex-col gap-3">
        <span className="kicker">Prossimi</span>
        {isLoading ? (
          <p className="note">Caricamento…</p>
        ) : !appointments ? (
          <NonCaricato query={appuntamentiQ} />
        ) : upcoming.length === 0 ? (
          <p className="note">Nessun appuntamento in programma.</p>
        ) : (
          <div className="flex flex-col gap-3">
            {upcoming.map(a => (
              <AppointmentCard
                key={a.id}
                appointment={a}
                now={now}
                modifica={modificheAperte.get(a.id)}
                rifiutata={modificheRifiutate.get(a.id)}
                onModify={() => navigate(`/booking/new?modifica=${a.id}`)}
                onCancel={id => cancelMut.mutate(id)}
                cancelPending={cancelMut.isPending}
                cancelError={
                  cancelMut.isError && (cancelMut.variables === a.id
                    || cancelMut.variables === modificheAperte.get(a.id)?.id)
                    ? errorText(cancelMut.error)
                    : undefined
                }
              />
            ))}
          </div>
        )}
      </section>

      {!attesaQ.data && !attesaQ.isLoading && appointments && (
        <NonCaricato compatto query={attesaQ} titolo="Lista d'attesa non caricata" />
      )}
      {activeWaitlist.length > 0 && (
        <section className="flex flex-col gap-3">
          <span className="kicker">Lista d'attesa</span>
          <div className="flex flex-col gap-2.5">
            {activeWaitlist.map(w => (
              <WaitlistCard
                key={w.id}
                entry={w}
                onLeave={() => leaveMut.mutate(w.id)}
                inCorso={leaveMut.isPending}
                leaveError={
                  leaveMut.isError && leaveMut.variables === w.id
                    ? errorText(leaveMut.error)
                    : undefined
                }
              />
            ))}
          </div>
        </section>
      )}

      {/* Past visits are a record, not a list of things to act on — they read
          as ruled lines rather than as panels. */}
      {past.length > 0 && (
        <section className="flex flex-col gap-3">
          <span className="kicker">Storico</span>
          <div className="flex flex-col">
            {past.slice(0, 10).map(a => (
              <div
                key={a.id}
                className="flex items-baseline gap-3 py-3 border-b border-rule-soft last:border-b-0"
              >
                <span className="flex-1 min-w-0 text-[13px] leading-relaxed text-ink-2">
                  <span className="tabular-nums first-letter:uppercase">
                    {format(parseISO(a.start_time), 'd MMM yyyy', { locale: it })}
                    {' · '}
                    {format(parseISO(a.start_time), 'HH:mm')}
                  </span>
                  <br />
                  <span className="text-ink-3">{a.collaborator_name}</span>
                </span>
                {/* Il prezzo solo per le visite: su una richiesta mai
                    confermata sembrava una visita fatta. */}
                {NON_AVVENUTA[a.status] ? (
                  <span className="text-[13px] text-ink-3 shrink-0">{NON_AVVENUTA[a.status]}</span>
                ) : (
                  <span className="text-[13px] tabular-nums text-muted-foreground shrink-0">
                    {a.total_price !== undefined ? `€${a.total_price.toFixed(2)}` : '–'}
                  </span>
                )}
              </div>
            ))}
          </div>
        </section>
      )}

      <section className="flex flex-col gap-3 border-t border-rule pt-5">
        <button
          type="button"
          onClick={() => setCambiaPassword(true)}
          className="self-start text-[13px] text-primary-dark hover:underline"
        >
          Cambia password
        </button>
      </section>
      {cambiaPassword && (
        <CambiaPasswordSheet
          minimo={MIN_PASSWORD} salva={clientChangePassword}
          onClose={() => setCambiaPassword(false)}
        />
      )}
    </div>
  )
}

function WaitlistCard({ entry: w, onLeave, leaveError, inCorso }: {
  entry: WaitlistEntryWithNames
  inCorso: boolean
  onLeave: () => void
  leaveError?: string
}) {
  const notified = w.status === 'notified'
  return (
    <div
      className={clsx(
        'panel px-5 py-4 flex flex-col gap-2.5',
        notified && 'border-primary bg-primary/10'
      )}
    >
      <div className="flex items-center justify-between gap-4">
        <div className="min-w-0 flex flex-col gap-1">
          {notified && (
            <span className="kicker text-primary-dark">Si è liberato un posto</span>
          )}
          <span className="font-heading text-[17px] tracking-[0.03em] text-foreground">
            {w.service_name}
          </span>
          <span className="text-[13px] text-muted-foreground tabular-nums">
            {w.preferred_date
              ? format(parseISO(w.preferred_date), 'EEEE d MMMM', { locale: it })
              : 'prima disponibilità'}
            {' · '}{w.collaborator_name ? `con ${w.collaborator_name}` : 'con chiunque'}
          </span>
          {w.notes && <span className="note">{w.notes}</span>}
          {notified && (
            <Link to="/booking/new" className="self-start text-[13px] text-primary-dark hover:underline">
              Prenota
            </Link>
          )}
          <span className="text-xs text-ink-3 tabular-nums">
            in lista dal {format(parseISO(w.created_at), 'd MMM yyyy', { locale: it })}
          </span>
        </div>
        <button
          onClick={onLeave}
          disabled={inCorso}
          className="text-[13px] text-danger hover:underline shrink-0 disabled:opacity-50"
        >
          Esci dalla lista
        </button>
      </div>
      {leaveError && (
        <p role="alert" className="text-[13px] text-danger border-l-2 border-danger bg-danger/[0.08] px-3 py-2.5">
          {leaveError}
        </p>
      )}
    </div>
  )
}

function AppointmentCard({
  appointment: a, now, modifica, rifiutata, onModify, onCancel, cancelPending, cancelError,
}: {
  appointment: Appointment
  now: Date
  /** Una richiesta di modifica di questo appuntamento, ancora in attesa. */
  modifica?: Appointment
  /** L'ultima richiesta di modifica che il salone non ha accettato. */
  rifiutata?: Appointment
  onModify: () => void
  onCancel: (id: number) => void
  cancelPending: boolean
  cancelError?: string
}) {
  // Annullare chiede conferma: prima bastava un tocco, anche per sbaglio, e
  // l'appuntamento spariva.
  const [conferma, setConferma] = useState(false)
  const services = a.service_names?.length ? a.service_names.join(' + ') : ''
  // Entro il preavviso delle impostazioni (`change_deadline`): oltre, si
  // telefona. Il server lo ricontrolla, qui serve a non offrire un tasto
  // che risponderebbe di no.
  const inTempo = !a.change_deadline || now < parseISO(a.change_deadline)
  const confermato = a.status === 'confirmed'
  const inAttesa = a.status === 'pending'
  const mostraRifiuto = confermato && !modifica && rifiutata
    && parseISO(rifiutata.created_at) > parseISO(a.created_at)
  return (
    <div className="panel px-5 py-4 flex flex-col gap-1.5">
      <div className="flex items-baseline justify-between gap-3">
        <span className="font-heading text-[19px] leading-tight tracking-[0.03em] text-foreground first-letter:uppercase">
          {format(parseISO(a.start_time), 'EEEE d MMMM', { locale: it })}
          <span className="text-ink-3 tabular-nums">
            {' · '}{format(parseISO(a.start_time), 'HH:mm')}
          </span>
        </span>
        <span className={clsx('status-badge shrink-0', `status-${a.status}`)}>
          {STATUS_LABELS[a.status]}
        </span>
      </div>

      <div className="flex items-baseline justify-between gap-3">
        <span className="text-[13px] text-muted-foreground truncate">
          {services || a.collaborator_name}
          {services && a.collaborator_name && (
            <span className="text-ink-3"> · {a.collaborator_name}</span>
          )}
        </span>
        {a.total_price !== undefined && (
          <span className="text-[15px] tabular-nums text-primary-dark shrink-0">
            €{a.total_price.toFixed(2)}
          </span>
        )}
      </div>

      {modifica && (
        <div className="border-l-2 border-primary bg-primary/[0.08] px-3 py-2.5 mt-2 flex flex-col gap-1.5">
          <span className="text-[13px] text-foreground">
            Hai chiesto di cambiarlo in:{' '}
            <strong className="font-medium first-letter:uppercase">
              {format(parseISO(modifica.start_time), "EEEE d MMMM 'alle' HH:mm", { locale: it })}
            </strong>
            {modifica.collaborator_name && ` con ${modifica.collaborator_name}`}
            {modifica.service_names?.length ? ` · ${modifica.service_names.join(' + ')}` : ''}
          </span>
          <span className="text-[13px] text-muted-foreground">
            In attesa del salone: fino ad allora vale l'appuntamento qui sopra.
          </span>
          <button
            onClick={() => onCancel(modifica.id)}
            disabled={cancelPending}
            className="self-start text-[13px] text-danger hover:underline disabled:opacity-50"
          >
            Ritira la richiesta di modifica
          </button>
        </div>
      )}

      {mostraRifiuto && (
        <p className="text-[13px] text-muted-foreground border-l-2 border-rule px-3 py-2 mt-2">
          Il salone non ha potuto accettare la modifica che avevi chiesto: resta
          questo appuntamento.
          {rifiutata.rejection_reason && <> Motivo: <em>{rifiutata.rejection_reason}</em></>}
        </p>
      )}

      {(confermato || inAttesa) && !inTempo && (
        <p className="text-[13px] text-muted-foreground mt-2">
          Per modificarlo o annullarlo ormai serve chiamare il salone al{' '}
          <a href={`tel:${TELEFONO.tel}`} className="text-primary-dark underline tabular-nums whitespace-nowrap">
            {TELEFONO.visibile}
          </a>.
        </p>
      )}

      {(confermato || inAttesa) && inTempo && !conferma && (
        <div className="flex gap-2 mt-2.5">
          {confermato && !modifica && (
            <button onClick={onModify} className="btn-secondary btn-sm flex-1">
              Modifica
            </button>
          )}
          <button onClick={() => setConferma(true)} className="btn-danger-outline btn-sm flex-1">
            {inAttesa ? 'Ritira la richiesta' : 'Annulla appuntamento'}
          </button>
        </div>
      )}

      {conferma && (
        <div className="flex flex-col gap-2 mt-2.5 border-t border-rule-soft pt-2.5">
          <span className="text-[13px] text-foreground">
            {inAttesa
              ? 'Ritirare la richiesta? Il salone verrà avvisato.'
              : 'Annullare l\'appuntamento? L\'orario verrà liberato e il salone avvisato.'}
          </span>
          <div className="flex gap-2">
            <button onClick={() => setConferma(false)} className="btn-secondary btn-sm flex-1">
              No
            </button>
            <button
              onClick={() => { onCancel(a.id); setConferma(false) }}
              disabled={cancelPending}
              className="btn-danger btn-sm flex-1 disabled:opacity-50"
            >
              {inAttesa ? 'Sì, ritira' : 'Sì, annulla'}
            </button>
          </div>
        </div>
      )}

      {cancelError && (
        <p role="alert" className="text-[13px] text-danger border-l-2 border-danger bg-danger/[0.08] px-3 py-2.5 mt-1">
          {cancelError}
        </p>
      )}
    </div>
  )
}
