import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { format } from 'date-fns'
import { it } from 'date-fns/locale'
import { joinWaitlist } from '@/services/publicApi'
import { Errore } from '@/components/ui'
import { testoErrore } from '@/utils/errori'
import { parseISO } from '@/utils/ora'
import type { Collaborator, Service } from '@/types'

/**
 * «Non trovi un orario?»: la strada per chi altrimenti chiuderebbe la pagina.
 *
 * Un'iscrizione vale per un servizio. Se ne ha scelti più d'uno si iscrive per
 * il primo e gli altri vanno nella nota, che il salone legge.
 */
export default function ListaAttesa({ servizi, collaboratore, giorno, collegata }: {
  servizi: Service[]
  collaboratore: Collaborator
  /** yyyy-MM-dd, o '' se non ne ha scelto uno. */
  giorno: string
  collegata: boolean
}) {
  const qc = useQueryClient()
  const [aperta, setAperta] = useState(false)
  const [conChiunque, setConChiunque] = useState(false)
  const [soloQuelGiorno, setSoloQuelGiorno] = useState(false)
  const [nota, setNota] = useState('')
  const [principale, ...altri] = servizi

  const iscrivi = useMutation({
    mutationFn: () => joinWaitlist({
      service_id: principale.id,
      collaborator_id: conChiunque ? null : collaboratore.id,
      preferred_date: soloQuelGiorno && giorno ? giorno : null,
      notes: [altri.length ? `Anche ${altri.map(s => s.name).join(' + ')}.` : '', nota.trim()]
        .filter(Boolean).join(' ') || null,
    }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['my-waitlist'] }),
  })

  if (iscrivi.isSuccess) {
    return (
      <div role="status" className="panel border-primary bg-primary/10 px-5 py-4 text-sm text-foreground">
        Sei in lista d'attesa per <strong className="font-medium">{principale.name}</strong>. Se si
        libera un posto ti scriviamo. La trovi nella tua{' '}
        <Link to="/booking/account" className="text-primary-dark underline">area personale</Link>.
      </div>
    )
  }

  return (
    <div className="panel px-5 py-4 flex flex-col gap-3">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-sm text-muted-foreground">
          Nessun orario va bene? Ti avvisiamo se si libera un posto.
        </p>
        {!collegata ? (
          <Link to="/login?next=%2Fbooking%2Fnew" className="btn-secondary btn-sm">
            Accedi per la lista d'attesa
          </Link>
        ) : !aperta && (
          <button type="button" onClick={() => setAperta(true)} className="btn-secondary btn-sm">
            Mettimi in lista d'attesa
          </button>
        )}
      </div>

      {collegata && aperta && (
        <form
          onSubmit={e => { e.preventDefault(); iscrivi.mutate() }}
          className="flex flex-col gap-3 border-t border-rule-soft pt-3"
        >
          <p className="text-sm text-foreground">
            {servizi.map(s => s.name).join(' + ')}, con {conChiunque ? 'chiunque' : collaboratore.first_name}
            {soloQuelGiorno && giorno
              ? `, ${format(parseISO(giorno), 'EEEE d MMMM', { locale: it })}`
              : ', il primo giorno possibile'}
          </p>
          <label className="flex items-center gap-2.5 text-sm text-foreground cursor-pointer">
            <input type="checkbox" checked={conChiunque} onChange={e => setConChiunque(e.target.checked)} />
            Va bene anche con un'altra persona
          </label>
          {giorno && (
            <label className="flex items-center gap-2.5 text-sm text-foreground cursor-pointer">
              <input type="checkbox" checked={soloQuelGiorno} onChange={e => setSoloQuelGiorno(e.target.checked)} />
              Mi interessa solo {format(parseISO(giorno), 'EEEE d MMMM', { locale: it })}
            </label>
          )}
          <div>
            <label className="label" htmlFor="nota-attesa">Quando puoi (facoltativo)</label>
            <input
              id="nota-attesa" className="input" maxLength={300}
              placeholder="Es. solo di pomeriggio"
              value={nota} onChange={e => setNota(e.target.value)}
            />
          </div>
          {iscrivi.isError && (
            <Errore>{testoErrore(iscrivi.error, 'Iscrizione non riuscita. Riprova.')}</Errore>
          )}
          <div className="flex gap-2">
            <button type="button" onClick={() => setAperta(false)} className="btn-secondary btn-sm flex-1">
              Annulla
            </button>
            <button type="submit" disabled={iscrivi.isPending} className="btn-primary btn-sm flex-1">
              {iscrivi.isPending ? 'Invio…' : 'Iscrivimi'}
            </button>
          </div>
        </form>
      )}
    </div>
  )
}
