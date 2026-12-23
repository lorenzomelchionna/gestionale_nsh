import { useEffect, useState } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { Link, useSearchParams } from 'react-router-dom'
import { format, parseISO } from 'date-fns'
import { Plus, ChevronRight, Users, Phone, Mail } from 'lucide-react'
import { getClients, getDeletedClients, createClient } from '@/services/api'
import type { Client } from '@/types'
import ClientFormSheet from '@/components/admin/ClientFormSheet'
import { useAuthStore } from '@/store/authStore'
import { PageHeader, SearchInput, EmptyState, SkeletonList, Pagination, NonCaricato } from '@/components/ui'

export default function ClientsPage() {
  const qc = useQueryClient()
  // Le schede nuove le crea solo l'admin: agli altri il server risponde 403.
  const isAdmin = useAuthStore(s => s.user?.role === 'admin')
  // Seeded from the URL so the search field in the top bar can hand a term
  // over to this page, which is the one index that looks in name, phone and
  // email at once.
  const [params] = useSearchParams()
  const [search, setSearch] = useState(params.get('q') ?? '')
  const [page, setPage] = useState(1)
  const [showCreate, setShowCreate] = useState(false)
  const [soloEliminate, setSoloEliminate] = useState(false)

  // Searching again from the top bar while already on this page only changes
  // the URL, so the term has to be picked up here as well as on mount.
  const q = params.get('q')
  useEffect(() => {
    if (q === null) return
    setSearch(q)
    setPage(1)
  }, [q])

  const elenco = useQuery({
    queryKey: ['clients', soloEliminate ? 'eliminate' : 'attive', page, search],
    queryFn: () => (soloEliminate ? getDeletedClients : getClients)({ page, search }),
  })

  const { data, isLoading } = elenco

  const createMut = useMutation({
    mutationFn: createClient,
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['clients'] })
      qc.invalidateQueries({ queryKey: ['clients-all'] })
      setShowCreate(false)
    },
  })

  const clients = data?.items ?? []

  return (
    <div className="space-y-5">
      <PageHeader
        title="Clienti"
        subtitle={data ? `${data.total} ${soloEliminate ? 'eliminate' : 'in archivio'}` : undefined}
        action={isAdmin ? (
          <button onClick={() => setShowCreate(true)} className="btn-primary">
            <Plus className="w-4 h-4" /> Nuovo cliente
          </button>
        ) : undefined}
      />

      <SearchInput
        value={search}
        onChange={v => { setSearch(v); setPage(1) }}
        placeholder="Cerca per nome, telefono, email..."
      />

      {isAdmin && (
        <button
          type="button"
          onClick={() => { setSoloEliminate(v => !v); setPage(1) }}
          className="text-[13px] text-primary-dark hover:underline"
        >
          {soloEliminate ? 'Torna alle clienti in archivio' : 'Schede eliminate'}
        </button>
      )}

      {isLoading ? (
        <SkeletonList rows={5} />
      ) : !data ? (
        <NonCaricato query={elenco} />
      ) : clients.length === 0 ? (
        <div className="panel">
          <EmptyState
            icon={Users}
            title={search ? 'Nessun risultato' : soloEliminate ? 'Nessuna scheda eliminata' : 'Nessun cliente'}
            description={
              search
                ? 'Prova con un altro nome, numero o email.'
                : soloEliminate ? 'Le schede eliminate compaiono qui e si possono ripristinare.'
                : isAdmin ? 'Aggiungi il primo cliente per iniziare.' : 'Le schede le crea un amministratore.'
            }
            action={
              !search && isAdmin && !soloEliminate && (
                <button onClick={() => setShowCreate(true)} className="btn-primary">
                  <Plus className="w-4 h-4" /> Nuovo cliente
                </button>
              )
            }
          />
        </div>
      ) : (
        <>
          {/* Phones: tappable cards. A 3-column table forces horizontal
              scrolling on a 375px screen, so the row becomes a card instead. */}
          <div className="space-y-2 sm:hidden">
            {clients.map(client => (
              <Link
                key={client.id}
                to={`/admin/clients/${client.id}`}
                className="card-interactive flex items-center gap-3 p-3.5"
              >
                <Avatar client={client} />
                <div className="min-w-0 flex-1">
                  <p className="font-medium text-foreground truncate">
                    {client.first_name} {client.last_name}
                  </p>
                  <div className="flex items-center gap-3 mt-0.5 text-[13px] text-muted-foreground">
                    {client.phone && (
                      <span className="flex items-center gap-1 truncate">
                        <Phone className="w-3 h-3 shrink-0" /> {client.phone}
                      </span>
                    )}
                    {!client.phone && client.email && (
                      <span className="flex items-center gap-1 truncate">
                        <Mail className="w-3 h-3 shrink-0" /> {client.email}
                      </span>
                    )}
                    {!client.phone && !client.email && <span>Nessun contatto</span>}
                  </div>
                </div>
                <ChevronRight className="w-4 h-4 text-muted-foreground shrink-0" />
              </Link>
            ))}
            {data && (
              <div className="card">
                <Pagination
                  page={page}
                  pages={data.pages}
                  total={data.total}
                  unit="clienti"
                  onChange={setPage}
                />
              </div>
            )}
          </div>

          {/* Tablet and up: the archive reads as the index it is. */}
          <div className="panel hidden sm:block">
            <table className="ledger">
              <thead>
                <tr>
                  <th>Nome</th>
                  <th>Telefono</th>
                  <th>Email</th>
                  <th className="w-10" />
                </tr>
              </thead>
              {/* The panel edge closes the last line, so the row rule would double it. */}
              <tbody className="[&_tr:last-child_td]:border-b-0">
                {clients.map(client => (
                  <tr key={client.id} className="transition-colors">
                    <td>
                      <span className="font-heading text-[15px] tracking-[0.03em]">
                        {client.first_name} {client.last_name}
                      </span>
                    </td>
                    <td className="text-muted-foreground tabular-nums">{client.phone ?? '–'}</td>
                    <td className="text-muted-foreground">{client.email ?? '–'}</td>
                    <td>
                      <Link
                        to={`/admin/clients/${client.id}`}
                        className="text-ink-3 hover:text-foreground inline-flex"
                        aria-label={`Apri scheda di ${client.first_name}`}
                      >
                        <ChevronRight className="w-4 h-4" />
                      </Link>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>

            {data && (
              <Pagination
                page={page}
                pages={data.pages}
                total={data.total}
                unit="clienti"
                onChange={setPage}
              />
            )}
          </div>
        </>
      )}

      {showCreate && (
        <ClientFormSheet
          onClose={() => { setShowCreate(false); createMut.reset() }}
          onSave={(payload) => createMut.mutate(payload)}
          loading={createMut.isPending}
          error={createMut.error}
        />
      )}
    </div>
  )
}

/** Initials in a ruled box — the register files a person under a label, it
    does not give them a portrait. */
function Avatar({ client }: { client: Client }) {
  return (
    <div className="w-10 h-10 border border-border bg-band flex items-center justify-center shrink-0">
      <span className="font-heading text-[13px] tracking-[0.06em] text-muted-foreground">
        {client.first_name?.[0]?.toUpperCase()}
        {client.last_name?.[0]?.toUpperCase()}
      </span>
    </div>
  )
}
