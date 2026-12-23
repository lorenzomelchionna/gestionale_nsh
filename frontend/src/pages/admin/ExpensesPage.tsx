import { useState } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { format } from 'date-fns'
import { Plus, Trash2, TrendingDown } from 'lucide-react'
import { getExpenses, createExpense, deleteExpense } from '@/services/api'
import type { Expense } from '@/types'
import Sheet from '@/components/ui/Sheet'
import Conferma from '@/components/admin/Conferma'
import { testoErrore } from '@/utils/errori'
import { aggiornaIncassi } from '@/utils/aggiorna'
import { PageHeader, EmptyState, SkeletonList, NonCaricato } from '@/components/ui'
import { adesso, parseISO } from '@/utils/ora'

const CATEGORIES = ['Affitto', 'Forniture', 'Utenze', 'Acquisto prodotti', 'Marketing', 'Altro']

export default function ExpensesPage() {
  const qc = useQueryClient()
  const today = format(adesso(), 'yyyy-MM-dd')
  const [dateFrom, setDateFrom] = useState(today.slice(0, 7) + '-01')
  const [dateTo, setDateTo] = useState(today)
  const [showCreate, setShowCreate] = useState(false)

  // Il server vuole tutte e due le date: con una vuota risponde errore.
  const conDate = Boolean(dateFrom && dateTo)
  const elenco = useQuery({
    queryKey: ['expenses', dateFrom, dateTo],
    queryFn: () => getExpenses({ date_from: dateFrom, date_to: dateTo }),
    enabled: conDate,
  })
  const { data, isLoading } = elenco

  const [daEliminare, setDaEliminare] = useState<Expense | null>(null)

  const inv = () => {
    qc.invalidateQueries({ queryKey: ['expenses'] })
    void aggiornaIncassi(qc)
  }
  const createMut = useMutation({
    mutationFn: createExpense,
    onSuccess: () => { inv(); setShowCreate(false) },
  })
  const deleteMut = useMutation({
    mutationFn: deleteExpense,
    onSuccess: () => { inv(); setDaEliminare(null) },
  })
  const chiediElimina = (e: Expense) => { deleteMut.reset(); setDaEliminare(e) }

  const expenses = data?.items ?? []
  const total = expenses.reduce((s, e) => s + e.amount, 0)

  return (
    <div className="space-y-5">
      <PageHeader
        title="Spese"
        action={
          <button onClick={() => { createMut.reset(); setShowCreate(true) }} className="btn-primary">
            <Plus className="w-4 h-4" /> Nuova spesa
          </button>
        }
      />

      {/* Period filters stack on phones; the total now sits on the foot band of
          the register, where a sum belongs. */}
      <div className="grid grid-cols-2 gap-3 sm:max-w-md">
        <div>
          <label className="label">Dal</label>
          <input type="date" className="input" value={dateFrom} onChange={e => setDateFrom(e.target.value)} />
        </div>
        <div>
          <label className="label">Al</label>
          <input type="date" className="input" value={dateTo} onChange={e => setDateTo(e.target.value)} />
        </div>
      </div>

      {isLoading ? (
        <SkeletonList rows={4} />
      ) : !conDate ? (
        <div className="panel">
          <EmptyState icon={TrendingDown} title="Scegli le due date" description="Servono sia «Dal» sia «Al»." />
        </div>
      ) : !data ? (
        <NonCaricato query={elenco} />
      ) : expenses.length === 0 ? (
        <div className="panel">
          <EmptyState
            icon={TrendingDown}
            title="Nessuna spesa nel periodo"
            description="Cambia le date o registra una nuova spesa."
          />
        </div>
      ) : (
        <>
          {/* Phones: ruled rows. Four columns and a delete control would only
              scroll sideways at this width. */}
          <div className="panel sm:hidden">
            <div className="divide-y divide-rule-soft">
              {expenses.map(e => (
                <div key={e.id} className="px-4 py-3.5 flex items-start gap-3">
                  <div className="min-w-0 flex-1">
                    <p className="text-foreground truncate">{e.description}</p>
                    <div className="flex items-baseline gap-2.5 mt-1">
                      <span className="font-heading text-[12px] uppercase tracking-[0.12em] text-muted-foreground">
                        {e.category}
                      </span>
                      <span className="text-xs text-ink-3 tabular-nums">
                        {format(parseISO(e.date), 'dd/MM/yyyy')}
                      </span>
                    </div>
                  </div>
                  <div className="flex items-center gap-2 shrink-0">
                    <span className="tabular-nums text-foreground">€{e.amount.toFixed(2)}</span>
                    <button
                      onClick={() => chiediElimina(e)}
                      className="btn-icon !w-9 !h-9 hover:text-danger"
                      aria-label={`Elimina spesa ${e.description}`}
                    >
                      <Trash2 className="w-4 h-4" />
                    </button>
                  </div>
                </div>
              ))}
            </div>
            <div className="bg-band border-t border-rule px-4 py-3 flex items-baseline justify-between">
              <span className="kicker">Totale spese</span>
              <span className="amount">€{total.toFixed(2)}</span>
            </div>
          </div>

          {/* The register itself, from sm up: banded head, hairline rows, a summed foot. */}
          <div className="panel hidden sm:block table-scroll">
            <table className="ledger">
              <thead>
                <tr>
                  <th>Descrizione</th>
                  <th>Categoria</th>
                  <th>Data</th>
                  <th className="!text-right">Importo</th>
                  <th className="w-12" />
                </tr>
              </thead>
              <tbody>
                {expenses.map(e => (
                  <tr key={e.id}>
                    <td>{e.description}</td>
                    <td>
                      <span className="font-heading text-[12px] uppercase tracking-[0.12em] text-muted-foreground">
                        {e.category}
                      </span>
                    </td>
                    <td className="tabular-nums text-ink-2 whitespace-nowrap">
                      {format(parseISO(e.date), 'dd/MM/yyyy')}
                    </td>
                    <td className="num">€{e.amount.toFixed(2)}</td>
                    <td className="!py-1 text-right">
                      <button
                        onClick={() => chiediElimina(e)}
                        className="btn-icon !w-9 !h-9 hover:text-danger"
                        aria-label={`Elimina spesa ${e.description}`}
                      >
                        <Trash2 className="w-4 h-4" />
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
              <tfoot>
                <tr>
                  <td colSpan={3} className="border-t border-rule">
                    <span className="kicker">Totale spese</span>
                  </td>
                  <td className="num border-t border-rule">
                    <span className="amount">€{total.toFixed(2)}</span>
                  </td>
                  <td className="border-t border-rule" />
                </tr>
              </tfoot>
            </table>
          </div>
        </>
      )}

      {showCreate && (
        <ExpenseFormModal
          onClose={() => setShowCreate(false)}
          onSave={(d) => createMut.mutate(d)}
          loading={createMut.isPending}
          error={createMut.isError ? testoErrore(createMut.error, 'Spesa non salvata. Riprova.') : null}
        />
      )}
      {daEliminare && (
        <Conferma
          titolo="Eliminare la spesa?"
          azione="Elimina"
          inCorso={deleteMut.isPending}
          errore={deleteMut.isError ? testoErrore(deleteMut.error, 'Spesa non eliminata. Riprova.') : null}
          onConferma={() => deleteMut.mutate(daEliminare.id)}
          onClose={() => setDaEliminare(null)}
        >
          <p>
            {daEliminare.description} · €{daEliminare.amount.toFixed(2)} · {format(parseISO(daEliminare.date), 'dd/MM/yyyy')}
          </p>
          <p className="text-muted-foreground">Non si può annullare.</p>
        </Conferma>
      )}
    </div>
  )
}

function ExpenseFormModal({ onClose, onSave, loading, error }: {
  onClose: () => void
  onSave: (d: Partial<Expense>) => void
  loading: boolean
  error: string | null
}) {
  const [form, setForm] = useState({
    description: '', amount: '', category: 'Forniture',
    date: format(adesso(), 'yyyy-MM-dd'), notes: '',
  })

  return (
    <Sheet
      onClose={onClose}
      title="Nuova spesa"
      size="sm"
      footer={
        <>
          <button type="button" onClick={onClose} className="btn-secondary btn-sm">Annulla</button>
          <button type="submit" form="expense-form" disabled={loading} className="btn-primary btn-sm">
            {loading ? 'Salvataggio...' : 'Salva'}
          </button>
        </>
      }
    >
      <form
        id="expense-form"
        onSubmit={(e) => { e.preventDefault(); onSave({ ...form, amount: Number(form.amount) }) }}
        className="space-y-4"
      >
        <div>
          <label className="label">Descrizione *</label>
          <input
            className="input"
            required
            value={form.description}
            onChange={e => setForm({ ...form, description: e.target.value })}
          />
        </div>
        <div className="grid grid-cols-2 gap-3">
          <div>
            <label className="label">Importo (€) *</label>
            <input
              className="input" type="number" inputMode="decimal" step="0.01" min="0.01" required
              value={form.amount}
              onChange={e => setForm({ ...form, amount: e.target.value })}
            />
          </div>
          <div>
            <label className="label">Data *</label>
            <input
              className="input" type="date" required
              value={form.date}
              onChange={e => setForm({ ...form, date: e.target.value })}
            />
          </div>
        </div>
        <div>
          <label className="label">Categoria</label>
          <select
            className="input"
            value={form.category}
            onChange={e => setForm({ ...form, category: e.target.value })}
          >
            {CATEGORIES.map(c => <option key={c} value={c}>{c}</option>)}
          </select>
        </div>
        {error && (
          <p role="alert" className="text-[13px] text-danger border-l-2 border-danger bg-danger/[0.08] px-3 py-2.5">
            {error}
          </p>
        )}
      </form>
    </Sheet>
  )
}
