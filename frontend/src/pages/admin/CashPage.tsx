import { useState } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { format } from 'date-fns'
import clsx from 'clsx'
import { Plus, Undo2, Wallet } from 'lucide-react'
import { getPayments, createPayment, reversePayment } from '@/services/api'
import type { Payment } from '@/types'
import Sheet from '@/components/ui/Sheet'
import { aggiornaAppuntamenti, aggiornaIncassi } from '@/utils/aggiorna'
import { PageHeader, EmptyState, NonCaricato, SkeletonList } from '@/components/ui'
import Conferma from '@/components/admin/Conferma'
import { testoErrore } from '@/utils/errori'
import ProdottiVenduti, { type RigaVendita, rigaValida, prezzoRiga, totaleProdotti } from '@/components/admin/ProdottiVenduti'
import { adesso, parseISO } from '@/utils/ora'

const METHOD_LABELS: Record<string, string> = { contanti: 'Contanti', carta: 'Carta', misto: 'Misto' }
const TYPE_LABELS: Record<string, string> = {
  servizio: 'Servizio', prodotto: 'Prodotto', 'gift card': 'Buono regalo',
}

/** I movimenti in uscita (storni e rimborsi) hanno il meno davanti all'euro. */
const euro = (n: number) => `${n < 0 ? '−' : ''}€${Math.abs(n).toFixed(2)}`

/** Un buono si annulla dalla sua pagina, o resterebbe spendibile. */
const stornabile = (p: Payment) =>
  p.amount > 0 && !p.reversed && p.type !== 'gift card'

const etichetta = (p: Payment) => {
  if (p.reverses_payment_id) return `Storno · ${TYPE_LABELS[p.type]}`
  if (p.amount < 0) return `Rimborso · ${TYPE_LABELS[p.type]}`
  return TYPE_LABELS[p.type]
}

/** The tender is named, not colour-coded: the register owns a single hue. */
function MethodLabel({ method }: { method: string }) {
  return (
    <span className="font-heading text-[12px] uppercase tracking-[0.12em] text-muted-foreground">
      {METHOD_LABELS[method]}
    </span>
  )
}

/** Ricava la quota contanti effettiva di un pagamento (inclusi i misti). */
function effectiveCash(p: Payment): number {
  if (p.method === 'contanti') return p.amount
  if (p.method === 'misto' && p.cash_amount != null) return p.cash_amount
  return 0
}

/** Ricava la quota carta effettiva di un pagamento (inclusi i misti). */
function effectiveCard(p: Payment): number {
  if (p.method === 'carta') return p.amount
  if (p.method === 'misto' && p.card_amount != null) return p.card_amount
  return 0
}

export default function CashPage() {
  const qc = useQueryClient()
  const today = format(adesso(), 'yyyy-MM-dd')
  const [dateFrom, setDateFrom] = useState(today)
  const [dateTo, setDateTo] = useState(today)
  const [showCreate, setShowCreate] = useState(false)

  // Il server vuole tutte e due le date: con una vuota risponde errore.
  const conDate = Boolean(dateFrom && dateTo)
  const elenco = useQuery({
    queryKey: ['payments', dateFrom, dateTo],
    queryFn: () => getPayments({ date_from: dateFrom + 'T00:00:00', date_to: dateTo + 'T23:59:59' }),
    enabled: conDate,
  })
  const { data, isLoading } = elenco

  const [daStornare, setDaStornare] = useState<Payment | null>(null)

  const inv = () => {
    void aggiornaIncassi(qc)
    // Una vendita al banco, o il suo storno, cambia la giacenza.
    qc.invalidateQueries({ queryKey: ['products'] })
  }
  const createMut = useMutation({
    mutationFn: createPayment,
    onSuccess: () => {
      inv()
      setShowCreate(false)
    },
  })

  const payments = data?.items ?? []
  const total = payments.reduce((s, p) => s + p.amount, 0)
  const cash  = payments.reduce((s, p) => s + effectiveCash(p), 0)
  const card  = payments.reduce((s, p) => s + effectiveCard(p), 0)

  // Un totale si scrive solo se gli incassi sono arrivati: «€0.00» per un
  // errore di rete è un numero falso.
  const somma = (n: number) => (data ? euro(n) : '–')

  return (
    <div className="space-y-5">
      <PageHeader
        title="Cassa"
        action={
          <button onClick={() => { createMut.reset(); setShowCreate(true) }} className="btn-primary">
            <Plus className="w-4 h-4" /> Registra incasso
          </button>
        }
      />

      {/* Filters */}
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

      {/* Summary — one panel divided into cells, not three floating cards. The
          total still spans the row on phones, where three side-by-side euro
          figures wrap mid-number. */}
      <div className="panel grid grid-cols-2 sm:grid-cols-3">
        <div className="col-span-2 sm:col-span-1 px-4 py-3.5 border-b border-rule-soft sm:border-b-0 sm:border-r">
          <span className="kicker">Totale incassato</span>
          <p className="font-heading text-[28px] leading-none tabular-nums text-foreground mt-2">
            {somma(total)}
          </p>
        </div>
        <div className="px-4 py-3.5 border-r border-rule-soft">
          <span className="kicker">Contanti</span>
          <p className="font-heading text-[22px] leading-none tabular-nums text-ink-2 mt-2">
            {somma(cash)}
          </p>
        </div>
        <div className="px-4 py-3.5">
          <span className="kicker">Carta</span>
          <p className="font-heading text-[22px] leading-none tabular-nums text-ink-2 mt-2">
            {somma(card)}
          </p>
        </div>
      </div>

      {isLoading ? (
        <SkeletonList rows={4} />
      ) : !conDate ? (
        <div className="panel">
          <EmptyState icon={Wallet} title="Scegli le due date" description="Servono sia «Dal» sia «Al»." />
        </div>
      ) : !data ? (
        <NonCaricato query={elenco} />
      ) : (<>
      {/* Phones: ruled rows. The five-column ledger needs real width to read. */}
      <div className="panel sm:hidden">
        {payments.length === 0 ? (
          <EmptyState icon={Wallet} title="Nessun incasso nel periodo" />
        ) : (
          <>
            <div className="divide-y divide-rule-soft">
              {payments.map(p => (
                <div key={p.id} className="px-4 py-3.5">
                  <div className="flex items-baseline justify-between gap-3">
                    <p className="text-foreground truncate">{etichetta(p)}</p>
                    <span className={clsx('tabular-nums shrink-0', p.reversed ? 'line-through text-ink-3' : 'text-foreground')}>
                      {euro(p.amount)}
                    </span>
                  </div>
                  <div className="flex items-baseline gap-2.5 mt-1 flex-wrap">
                    <MethodLabel method={p.method} />
                    <span className="text-xs text-ink-3 tabular-nums">
                      {format(parseISO(p.date), 'dd/MM/yyyy HH:mm')}
                    </span>
                    {p.method === 'misto' && p.cash_amount != null && p.card_amount != null && (
                      <span className="text-xs text-muted-foreground tabular-nums">
                        {euro(p.cash_amount)} + {euro(p.card_amount)}
                      </span>
                    )}
                  </div>
                  {p.notes && <p className="text-[13px] text-muted-foreground mt-1.5">{p.notes}</p>}
                  {p.reversed && <p className="text-xs text-ink-3 mt-1">Stornato</p>}
                  {stornabile(p) && (
                    <button onClick={() => setDaStornare(p)} className="btn-secondary btn-sm mt-2">
                      <Undo2 className="w-3.5 h-3.5" /> Storna
                    </button>
                  )}
                </div>
              ))}
            </div>
            <div className="bg-band border-t border-rule px-4 py-3 flex items-baseline justify-between">
              <span className="kicker">Totale incassato</span>
              <span className="amount">{euro(total)}</span>
            </div>
          </>
        )}
      </div>

      {/* The register itself, from sm up: banded head, hairline rows, a summed foot. */}
      <div className="panel hidden sm:block table-scroll">
        <table className="ledger">
          <thead>
            <tr>
              <th>Data</th>
              <th>Tipo</th>
              <th>Metodo</th>
              <th className="!text-right">Importo</th>
              <th>Note</th>
              <th className="w-px" />
            </tr>
          </thead>
          <tbody>
            {payments.length === 0 && (
              <tr>
                <td colSpan={6}>
                  <p className="note text-center py-5">Nessun incasso nel periodo</p>
                </td>
              </tr>
            )}
            {payments.map(p => (
              <tr key={p.id}>
                <td className="tabular-nums text-ink-2 whitespace-nowrap">
                  {format(parseISO(p.date), 'dd/MM/yyyy HH:mm')}
                </td>
                <td>{etichetta(p)}</td>
                <td>
                  <div className="flex items-baseline gap-2">
                    <MethodLabel method={p.method} />
                    {p.method === 'misto' && p.cash_amount != null && p.card_amount != null && (
                      <span className="text-xs text-ink-3 tabular-nums whitespace-nowrap">
                        {euro(p.cash_amount)} + {euro(p.card_amount)}
                      </span>
                    )}
                  </div>
                </td>
                <td className={clsx('num', p.reversed && 'line-through text-ink-3')}>{euro(p.amount)}</td>
                <td className="text-muted-foreground">{p.notes ?? '–'}</td>
                <td className="!py-1 text-right whitespace-nowrap">
                  {p.reversed && <span className="text-xs text-ink-3">Stornato</span>}
                  {stornabile(p) && (
                    <button onClick={() => setDaStornare(p)} className="btn-secondary btn-sm">
                      <Undo2 className="w-3.5 h-3.5" /> Storna
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
          {payments.length > 0 && (
            <tfoot>
              <tr>
                <td colSpan={3} className="border-t border-rule">
                  <span className="kicker">Totale incassato</span>
                </td>
                <td className="num border-t border-rule">
                  <span className="amount">{euro(total)}</span>
                </td>
                <td colSpan={2} className="border-t border-rule" />
              </tr>
            </tfoot>
          )}
        </table>
      </div>
      </>)}

      {daStornare && (
        <StornoSheet
          payment={daStornare}
          onClose={() => setDaStornare(null)}
          onFatto={() => {
            inv()
            // La visita torna da incassare.
            void aggiornaAppuntamenti(qc)
            setDaStornare(null)
          }}
        />
      )}

      {showCreate && (
        <PaymentFormModal
          onClose={() => setShowCreate(false)}
          onSave={(d) => createMut.mutate(d)}
          loading={createMut.isPending}
          error={createMut.error ? testoErrore(createMut.error, 'Incasso non registrato. Riprova.') : null}
        />
      )}
    </div>
  )
}

function StornoSheet({ payment: p, onClose, onFatto }: {
  payment: Payment
  onClose: () => void
  onFatto: () => void
}) {
  const [motivo, setMotivo] = useState('')
  const storna = useMutation({
    mutationFn: () => reversePayment(p.id, motivo.trim()),
    onSuccess: onFatto,
  })
  return (
    <Conferma
      titolo="Storna incasso"
      azione={`Storna ${euro(p.amount)}`}
      inCorso={storna.isPending}
      errore={storna.isError ? testoErrore(storna.error, 'Storno non riuscito. Riprova.') : null}
      disabilitata={!motivo.trim()}
      onConferma={() => storna.mutate()}
      onClose={onClose}
    >
      <p>
        {TYPE_LABELS[p.type]} · {METHOD_LABELS[p.method]} · {format(parseISO(p.date), 'dd/MM/yyyy HH:mm')}
      </p>
      <p className="text-muted-foreground">
        Nella cassa di oggi entra una riga di {euro(-p.amount)}; l'incasso resta scritto.
        {p.type === 'prodotto' && ' I prodotti venduti tornano a magazzino.'}
        {p.type === 'servizio' && p.appointment_id != null &&
          ' La visita torna da incassare, dal calendario.'}
      </p>
      <div>
        <label className="label" htmlFor="motivo-storno">Motivo *</label>
        <input
          id="motivo-storno" className="input" maxLength={300}
          placeholder="Es. aveva pagato con carta"
          value={motivo} onChange={e => setMotivo(e.target.value)}
        />
      </div>
    </Conferma>
  )
}

interface FormData {
  amount: string
  method: string
  type: string
  notes: string
  cashAmount: string
  cardAmount: string
}

function PaymentFormModal({ onClose, onSave, loading, error }: {
  onClose: () => void
  onSave: (d: any) => void
  loading: boolean
  error: string | null
}) {
  const [form, setForm] = useState<FormData>({
    amount: '', method: 'contanti', type: 'servizio', notes: '',
    cashAmount: '', cardAmount: '',
  })
  // Vendita al banco (richiesta del 2026-10-09): chi entra solo a comprare.
  // Con dei prodotti scelti l'importo è la loro somma, e non si scrive.
  const [righe, setRighe] = useState<RigaVendita[]>([])
  const vendita = form.type === 'prodotto' && righe.length > 0
  const totaleVendita = totaleProdotti(righe)
  const venditaOk = righe.every(rigaValida) && totaleVendita > 0
  const importo = vendita ? totaleVendita : Number(form.amount)
  const splitOk = form.method !== 'misto' || Math.abs(
    (parseFloat(form.cashAmount) || 0) + (parseFloat(form.cardAmount) || 0) - importo,
  ) <= 0.01

  const set = (k: keyof FormData, v: string) => {
    setForm(prev => {
      const next = { ...prev, [k]: v }
      // Se cambia uno dei due sotto-importi, aggiorna il totale automaticamente
      if ((k === 'cashAmount' || k === 'cardAmount') && next.method === 'misto') {
        const c = parseFloat(next.cashAmount) || 0
        const ca = parseFloat(next.cardAmount) || 0
        next.amount = (c + ca).toFixed(2)
      }
      return next
    })
  }

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault()
    if (vendita && (!venditaOk || !splitOk)) return
    const payload: any = {
      amount: vendita ? Number(totaleVendita.toFixed(2)) : Number(form.amount),
      method: form.method,
      type: form.type,
      notes: form.notes || undefined,
    }
    if (form.method === 'misto') {
      payload.cash_amount = Number(form.cashAmount)
      payload.card_amount = Number(form.cardAmount)
    }
    if (vendita) {
      payload.products = righe.map(r => ({
        product_id: r.product.id, quantity: r.quantity, unit_price: prezzoRiga(r),
      }))
    }
    onSave(payload)
  }

  const isMisto = form.method === 'misto'

  return (
    <Sheet
      onClose={onClose}
      title="Registra incasso"
      size="sm"
      footer={
        <>
          <button type="button" onClick={onClose} className="btn-secondary btn-sm">Annulla</button>
          <button
            type="submit" form="payment-form"
            disabled={loading || (vendita && (!venditaOk || !splitOk))}
            className="btn-primary btn-sm disabled:opacity-50"
          >
            Salva
          </button>
        </>
      }
    >
      <form id="payment-form" onSubmit={handleSubmit} className="space-y-4">
        <div>
          <label className="label">Tipo</label>
          <select className="input" value={form.type} onChange={e => set('type', e.target.value)}>
            <option value="servizio">Servizio</option>
            <option value="prodotto">Prodotto</option>
          </select>
        </div>

        {form.type === 'prodotto' && (
          <>
            <ProdottiVenduti righe={righe} onChange={setRighe} />
            {vendita && (
              <p className="flex items-baseline justify-between gap-3 border-t border-rule-soft pt-2.5">
                <span className="kicker">Totale prodotti</span>
                <span className="amount">€{totaleVendita.toFixed(2)}</span>
              </p>
            )}
          </>
        )}

        <div>
          <label className="label">Metodo</label>
          <select className="input" value={form.method} onChange={e => set('method', e.target.value)}>
            <option value="contanti">Contanti</option>
            <option value="carta">Carta</option>
            <option value="misto">Misto (contanti + carta)</option>
          </select>
        </div>

        {isMisto ? (
          /* Split payment: two sub-amounts, total computed automatically */
          <div className="space-y-2.5">
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="label">Contanti (€) *</label>
                <input
                  className="input"
                  type="number" step="0.01" min="0.01" required
                  placeholder="0.00"
                  value={form.cashAmount}
                  onChange={e => set('cashAmount', e.target.value)}
                />
              </div>
              <div>
                <label className="label">Carta (€) *</label>
                <input
                  className="input"
                  type="number" step="0.01" min="0.01" required
                  placeholder="0.00"
                  value={form.cardAmount}
                  onChange={e => set('cardAmount', e.target.value)}
                />
              </div>
            </div>
            {vendita ? (
              !splitOk && (
                <p className="text-xs text-danger">
                  Contanti + carta deve fare €{totaleVendita.toFixed(2)}, il totale dei prodotti.
                </p>
              )
            ) : form.amount && (
              <p className="flex items-baseline justify-between gap-3 border-t border-rule-soft pt-2.5">
                <span className="kicker">Totale</span>
                <span className="amount">€{Number(form.amount).toFixed(2)}</span>
              </p>
            )}
          </div>
        ) : vendita ? null : (
          <div>
            <label className="label">Importo (€) *</label>
            <input
              className="input" type="number" step="0.01" min="0.01" required
              value={form.amount}
              onChange={e => set('amount', e.target.value)}
            />
          </div>
        )}

        <div>
          <label className="label">Note</label>
          <input className="input" value={form.notes} onChange={e => set('notes', e.target.value)} />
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
