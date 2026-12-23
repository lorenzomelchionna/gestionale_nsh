import { useState } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import { format } from 'date-fns'
import { Search, X } from 'lucide-react'
import { createWaitlistEntry, getClients, getCollaborators, getServices } from '@/services/api'
import Sheet from '@/components/ui/Sheet'
import { Errore, NonCaricato } from '@/components/ui'
import { testoErrore } from '@/utils/errori'
import { adesso } from '@/utils/ora'
import type { Client, WaitlistEntryWithNames } from '@/types'

/** Il salone mette in lista una cliente che ha chiamato e non ha trovato posto. */
export default function IscriviListaSheet({ onClose, onFatto }: {
  onClose: () => void
  onFatto: (e: WaitlistEntryWithNames) => void
}) {
  const [cerca, setCerca] = useState('')
  const [cliente, setCliente] = useState<Client | null>(null)
  const [servizio, setServizio] = useState('')
  const [collaboratore, setCollaboratore] = useState('')
  const [giorno, setGiorno] = useState('')
  const [nota, setNota] = useState('')

  const termine = cerca.trim()
  const trovateQ = useQuery({
    queryKey: ['clients', 'lista-attesa', termine],
    queryFn: () => getClients({ search: termine, page_size: 8 }),
    enabled: termine.length >= 2 && !cliente,
  })
  const serviziQ = useQuery({
    queryKey: ['services', 'attivi'],
    queryFn: () => getServices({ active_only: true }),
  })
  const collaboratoriQ = useQuery({
    queryKey: ['collaborators-active'],
    queryFn: () => getCollaborators({ active_only: true }),
  })
  // Solo chi quel servizio lo fa.
  const collaboratori = (collaboratoriQ.data?.items ?? [])
    .filter(c => !servizio || c.service_ids.includes(Number(servizio)))

  const crea = useMutation({
    mutationFn: () => createWaitlistEntry(cliente!.id, {
      service_id: Number(servizio),
      collaborator_id: collaboratore ? Number(collaboratore) : null,
      preferred_date: giorno || null,
      notes: nota.trim() || null,
    }),
    onSuccess: onFatto,
  })

  return (
    <Sheet
      onClose={onClose}
      title="Iscrivi alla lista d'attesa"
      footer={
        <>
          <button type="button" onClick={onClose} className="btn-secondary btn-sm">Annulla</button>
          <button
            type="submit" form="iscrivi-lista" className="btn-primary btn-sm"
            disabled={!cliente || !servizio || crea.isPending}
          >
            {crea.isPending ? 'Salvataggio…' : 'Iscrivi'}
          </button>
        </>
      }
    >
      <form
        id="iscrivi-lista" className="space-y-4"
        onSubmit={e => { e.preventDefault(); if (cliente && servizio) crea.mutate() }}
      >
        <div>
          <label className="label" htmlFor="lista-cliente">Cliente *</label>
          {cliente ? (
            <div className="input flex items-center justify-between gap-2">
              <span className="truncate">
                {cliente.first_name} {cliente.last_name}{cliente.phone ? ` · ${cliente.phone}` : ''}
              </span>
              <button type="button" onClick={() => setCliente(null)} aria-label="Cambia cliente">
                <X className="w-4 h-4 text-ink-3" />
              </button>
            </div>
          ) : (
            <>
              <div className="relative">
                <Search className="w-4 h-4 absolute left-3 top-1/2 -translate-y-1/2 text-ink-3" />
                <input
                  id="lista-cliente" className="input pl-9" autoComplete="off"
                  placeholder="Cerca per nome o telefono…"
                  value={cerca} onChange={e => setCerca(e.target.value)}
                />
              </div>
              {termine.length >= 2 && (
                <ul className="mt-2 border border-rule divide-y divide-rule max-h-52 overflow-y-auto">
                  {trovateQ.isError ? (
                    <li className="px-3 py-2"><NonCaricato compatto query={trovateQ} /></li>
                  ) : !trovateQ.data ? (
                    <li className="px-3 py-2 text-[13px] text-ink-3">Cerco…</li>
                  ) : trovateQ.data.items.length === 0 ? (
                    <li className="px-3 py-2 text-[13px] text-ink-3">Nessuna cliente trovata.</li>
                  ) : trovateQ.data.items.map(c => (
                    <li key={c.id}>
                      <button
                        type="button" onClick={() => setCliente(c)}
                        className="w-full text-left px-3 py-2 text-[13px] hover:bg-foreground/[0.05]"
                      >
                        {c.first_name} {c.last_name}
                        {c.phone && <span className="text-ink-3"> · {c.phone}</span>}
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </>
          )}
        </div>
        <div>
          <label className="label" htmlFor="lista-servizio">Servizio *</label>
          <select
            id="lista-servizio" className="input" required value={servizio}
            onChange={e => { setServizio(e.target.value); setCollaboratore('') }}
          >
            <option value="">Seleziona servizio…</option>
            {serviziQ.data?.items.map(s => <option key={s.id} value={s.id}>{s.name}</option>)}
          </select>
          {serviziQ.isError && <NonCaricato compatto query={serviziQ} />}
        </div>
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <div>
            <label className="label" htmlFor="lista-con">Con chi</label>
            <select
              id="lista-con" className="input" value={collaboratore}
              onChange={e => setCollaboratore(e.target.value)}
            >
              <option value="">Chiunque</option>
              {collaboratori.map(c => (
                <option key={c.id} value={c.id}>{c.first_name} {c.last_name}</option>
              ))}
            </select>
          </div>
          <div>
            <label className="label" htmlFor="lista-giorno">Giorno preferito</label>
            <input
              id="lista-giorno" type="date" className="input tabular-nums"
              min={format(adesso(), 'yyyy-MM-dd')}
              value={giorno} onChange={e => setGiorno(e.target.value)}
            />
          </div>
        </div>
        <div>
          <label className="label" htmlFor="lista-nota">Nota</label>
          <input
            id="lista-nota" className="input" maxLength={300} placeholder="Es. solo di pomeriggio"
            value={nota} onChange={e => setNota(e.target.value)}
          />
        </div>
        {crea.isError && <Errore>{testoErrore(crea.error, 'Iscrizione non riuscita. Riprova.')}</Errore>}
      </form>
    </Sheet>
  )
}
