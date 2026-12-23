import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { format } from 'date-fns'
import { it } from 'date-fns/locale'
import { Send, Eye, Mail, MessageCircle } from 'lucide-react'
import { getInvii, getProducts, previewMessage, sendMessage } from '@/services/api'
import type { InvioMassa, MessageFilter, FilterType, PreviewResponse } from '@/types'
import { PageHeader } from '@/components/ui'
import Sheet from '@/components/ui/Sheet'
import clsx from 'clsx'
import { parseISO } from '@/utils/ora'

type Channel = 'email' | 'whatsapp' | 'both'

const FILTER_OPTIONS: { value: FilterType; label: string }[] = [
  { value: 'all',            label: 'Tutti i clienti' },
  { value: 'product_buyers', label: 'Acquirenti di un prodotto' },
  { value: 'inactive',       label: 'Clienti inattivi' },
  { value: 'birthday_month', label: 'Compleanno nel mese' },
]

const MONTHS = [
  'Gennaio', 'Febbraio', 'Marzo', 'Aprile', 'Maggio', 'Giugno',
  'Luglio', 'Agosto', 'Settembre', 'Ottobre', 'Novembre', 'Dicembre',
]

type Rifiuto = { response?: { status?: number; data?: { detail?: unknown } } }

/** Cosa dire quando il server rifiuta o non risponde. */
function inParole(errore: unknown, altrimenti: string): string {
  const detail = (errore as Rifiuto)?.response?.data?.detail
  return typeof detail === 'string' ? detail : altrimenti
}

const clienti = (n: number) => (n === 1 ? '1 cliente' : `${n} clienti`)

function Errore({ children }: { children: React.ReactNode }) {
  return <p role="alert" className="text-[13px] text-danger bg-danger/10 px-3 py-2.5">{children}</p>
}

/** A titled sheet: the section named on its band, the controls underneath. */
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

/** A squared option cell; the chosen one is marked in gold, as everywhere. */
function Option({ on, onClick, children }: {
  on: boolean
  onClick: () => void
  children: React.ReactNode
}) {
  return (
    <button
      onClick={onClick}
      aria-pressed={on}
      className={clsx(
        'flex items-center justify-center gap-2 px-3 py-2.5 min-h-touch border text-[13px] transition-colors text-center',
        on
          ? 'border-primary bg-primary/10 text-primary-dark'
          : 'border-border text-muted-foreground hover:bg-foreground/[0.05]'
      )}
    >
      {children}
    </button>
  )
}

export default function MessagingPage() {
  const [subject, setSubject] = useState('')
  const [body, setBody] = useState('')
  const [filter, setFilter] = useState<MessageFilter>({ type: 'all' })
  const [channel, setChannel] = useState<Channel>('both')
  const [previewResult, setPreviewResult] = useState<PreviewResponse | null>(null)
  // Quante clienti riceveranno il messaggio: finché c'è, si sta chiedendo conferma.
  const [daConfermare, setDaConfermare] = useState<PreviewResponse | null>(null)
  const [partito, setPartito] = useState(false)
  const qc = useQueryClient()

  const { data: productsData } = useQuery({
    queryKey: ['products'],
    queryFn: () => getProducts({ active_only: true }),
  })
  const products = productsData?.items ?? []

  const richiesta = { subject, body, filter, channel }

  // L'anteprima vale per quello che c'era scritto quando la si è chiesta.
  const cambia = <T,>(imposta: (v: T) => void) => (v: T) => {
    imposta(v)
    setPreviewResult(null)
    setPartito(false)
  }

  const previewMut = useMutation({
    mutationFn: () => previewMessage(richiesta),
    onSuccess: setPreviewResult,
  })

  // «Invia» conta prima le destinatarie, adesso, e chiede conferma.
  const contaMut = useMutation({
    mutationFn: () => previewMessage(richiesta),
    onSuccess: (data) => { sendMut.reset(); setDaConfermare(data) },
  })

  const sendMut = useMutation({
    mutationFn: (ripeti: boolean) => sendMessage({ ...richiesta, ripeti }),
    onSuccess: () => {
      setDaConfermare(null)
      setPreviewResult(null)
      setPartito(true)
      // Vuoti: con il testo ancora lì, un altro clic lo rimandava a tutte.
      setSubject('')
      setBody('')
    },
    // Anche se la risposta si è persa per strada: se è partito, l'elenco lo dice.
    onSettled: () => qc.invalidateQueries({ queryKey: ['invii-massa'] }),
  })
  const giaPartito = (sendMut.error as Rifiuto | null)?.response?.status === 409

  const { data: invii } = useQuery({
    queryKey: ['invii-massa'],
    queryFn: getInvii,
    // Finché ce n'è uno in corso si guarda avanzare.
    refetchInterval: q => (q.state.data?.some(i => i.in_corso) ? 3000 : false),
  })

  // WA mode: no subject required
  // Il gruppo va scelto per intero: a metà erano zero clienti, o i 90 giorni
  // che il server mette da sé, senza che nessuno lo dicesse.
  const manca = filter.type === 'product_buyers' && !filter.product_id ? 'Scegli il prodotto.'
    : filter.type === 'birthday_month' && !filter.birthday_month ? 'Scegli il mese.'
    : filter.type === 'inactive' && !filter.inactive_days ? 'Scrivi da quanti giorni.'
    : ''
  const canSend = !manca && body.trim() && (channel === 'whatsapp' || subject.trim())

  return (
    <div className="space-y-5 max-w-2xl">
      <PageHeader title="Messaggi ai clienti" />

      <Section title="Destinatari">
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
          {FILTER_OPTIONS.map(opt => (
            <Option
              key={opt.value}
              on={filter.type === opt.value}
              onClick={() => cambia(setFilter)({
                type: opt.value, inactive_days: opt.value === 'inactive' ? 90 : undefined,
              })}
            >
              {opt.label}
            </Option>
          ))}
        </div>

        {filter.type === 'product_buyers' && (
          <div>
            <label className="label">Prodotto</label>
            <select
              className="input"
              value={filter.product_id ?? ''}
              onChange={e => cambia(setFilter)({ ...filter, product_id: e.target.value ? Number(e.target.value) : undefined })}
            >
              <option value="">Seleziona prodotto…</option>
              {products.map(p => (
                <option key={p.id} value={p.id}>{p.name}</option>
              ))}
            </select>
          </div>
        )}

        {filter.type === 'inactive' && (
          <div>
            <label className="label">Inattivi da almeno (giorni)</label>
            <input
              type="number" min={1} className="input w-32 tabular-nums"
              value={filter.inactive_days ?? ''}
              onChange={e => cambia(setFilter)({ ...filter, inactive_days: Number(e.target.value) || undefined })}
            />
          </div>
        )}

        {filter.type === 'birthday_month' && (
          <div>
            <label className="label">Mese di compleanno</label>
            <select
              className="input"
              value={filter.birthday_month ?? ''}
              onChange={e => cambia(setFilter)({ ...filter, birthday_month: e.target.value ? Number(e.target.value) : undefined })}
            >
              <option value="">Seleziona mese…</option>
              {MONTHS.map((m, i) => (
                <option key={i + 1} value={i + 1}>{m}</option>
              ))}
            </select>
          </div>
        )}
        {manca && <p className="note">{manca}</p>}
      </Section>

      <Section title="Canale">
        <div className="grid grid-cols-3 gap-2">
          {([
            { value: 'email',    label: 'Email',    icon: Mail },
            { value: 'whatsapp', label: 'WhatsApp', icon: MessageCircle },
            { value: 'both',     label: 'Entrambi', icon: Send },
          ] as const).map(opt => {
            const Icon = opt.icon
            return (
              <Option
                key={opt.value}
                on={channel === opt.value}
                onClick={() => cambia(setChannel)(opt.value)}
              >
                <Icon className="w-4 h-4 shrink-0" />
                {opt.label}
              </Option>
            )
          })}
        </div>
        <p className="note">
          {channel === 'email' && "Solo i clienti con email riceveranno il messaggio."}
          {channel === 'whatsapp' && "Solo i clienti con telefono riceveranno il messaggio (WhatsApp deve essere abilitato in Impostazioni)."}
          {channel === 'both' && "Ogni cliente riceverà su entrambi i canali se ha email e telefono."}
        </p>
      </Section>

      <Section title="Messaggio">
        {channel !== 'whatsapp' && (
          <div>
            <label className="label">
              Oggetto {channel === 'both' && <span className="normal-case tracking-normal">(solo email)</span>}
            </label>
            <input
              className="input"
              placeholder="Es. Offerta speciale per te!"
              value={subject}
              onChange={e => cambia(setSubject)(e.target.value)}
            />
          </div>
        )}
        <div>
          <label className="label">Testo</label>
          <textarea
            className="input"
            rows={5}
            placeholder={
              channel === 'whatsapp'
                ? "Scrivi qui il messaggio (WA, no HTML). Usa {nome} per personalizzare."
                : "Scrivi qui il messaggio… Usa {nome} per personalizzare."
            }
            value={body}
            onChange={e => cambia(setBody)(e.target.value)}
          />
          {channel === 'whatsapp' && (
            <p className="text-xs text-ink-3 mt-1.5">
              WA non supporta HTML — il testo viene inviato così com'è.
            </p>
          )}
        </div>
      </Section>

      <div className="flex gap-2.5">
        <button
          className="btn-secondary"
          disabled={!canSend || previewMut.isPending}
          onClick={() => previewMut.mutate()}
        >
          <Eye className="w-4 h-4" />
          {previewMut.isPending ? 'Caricamento…' : 'Anteprima destinatari'}
        </button>
        <button
          className="btn-primary"
          disabled={!canSend || contaMut.isPending || sendMut.isPending}
          onClick={() => contaMut.mutate()}
        >
          <Send className="w-4 h-4" />
          {contaMut.isPending ? 'Conto le clienti…' : 'Invia messaggio'}
        </button>
      </div>

      {previewMut.isError && (
        <Errore>{inParole(previewMut.error, 'Non sono riuscito a caricare i destinatari. Riprova.')}</Errore>
      )}
      {contaMut.isError && (
        <Errore>{inParole(contaMut.error, 'Non sono riuscito a contare i destinatari. Il messaggio non è partito: riprova.')}</Errore>
      )}
      {partito && (
        <p role="status" className="text-[13px] bg-primary/10 text-primary-dark dark:text-primary px-3 py-2.5">
          Messaggio preso in carico: parte un po’ alla volta, anche se chiudi questa pagina.
          Qui sotto vedi a che punto è.
        </p>
      )}

      {/* Who would receive it — the list is capped at ten, and says so, rather
          than quietly showing a slice as if it were the whole. */}
      {previewResult && (
        <div className="panel">
          <div className="band px-5 py-3 flex items-baseline gap-2">
            <span className="kicker">Destinatari trovati</span>
            <span className="ml-auto font-heading text-lg text-foreground tabular-nums">
              {previewResult.count}
            </span>
          </div>
          <p className="note px-5 py-2.5 border-b border-rule-soft">{raggiunte(previewResult, channel)}</p>
          {previewResult.count > 0 && (
            <>
              {previewResult.recipients.slice(0, 10).map(r => (
                <div
                  key={r.id}
                  className="flex items-baseline justify-between gap-3 px-5 py-2.5 border-b border-rule-soft"
                >
                  <span className="text-sm text-foreground truncate">
                    {r.first_name} {r.last_name}
                  </span>
                  <span className="text-[13px] text-ink-3 truncate">
                    {r.email ?? 'nessuna email'}
                  </span>
                </div>
              ))}
              {previewResult.count > 10 && (
                <p className="ledger-foot">…e altri {previewResult.count - 10}</p>
              )}
            </>
          )}
        </div>
      )}

      {!!invii?.length && (
        <Section title="Ultimi invii">
          {invii.map(i => <Invio key={i.id} invio={i} />)}
        </Section>
      )}

      {daConfermare && (
        <Sheet
          onClose={() => { if (!sendMut.isPending) setDaConfermare(null) }}
          title={daConfermare.raggiungibili ? `Mandare a ${clienti(daConfermare.raggiungibili)}?` : 'Nessuno da raggiungere'}
          size="sm"
          footer={
            <>
              <button
                type="button" className="btn-secondary btn-sm"
                disabled={sendMut.isPending} onClick={() => setDaConfermare(null)}
              >
                Annulla
              </button>
              {daConfermare.raggiungibili > 0 && (
                <button
                  type="button" className="btn-primary btn-sm"
                  disabled={sendMut.isPending} onClick={() => sendMut.mutate(giaPartito)}
                >
                  {sendMut.isPending ? 'Invio…' : giaPartito ? 'Manda di nuovo' : 'Invia adesso'}
                </button>
              )}
            </>
          }
        >
          <div className="space-y-4">
            <p className="text-sm text-foreground">
              {raggiunte(daConfermare, channel)}
              {daConfermare.raggiungibili > 0 && ' Una volta partito non si può fermare.'}
            </p>
            {channel !== 'email' && daConfermare.via_whatsapp > 0 && (
              <p className="note">
                Su WhatsApp arriva solo a chi ha scritto al salone nelle ultime 24 ore: è una regola di WhatsApp.
              </p>
            )}
            <div className="border border-border px-3 py-2.5 max-h-40 overflow-y-auto">
              {channel !== 'whatsapp' && <p className="text-sm font-medium text-foreground">{subject}</p>}
              <p className="text-[13px] text-muted-foreground whitespace-pre-wrap">{body}</p>
            </div>
            {sendMut.isError && (
              <Errore>
                {giaPartito
                  ? `${inParole(sendMut.error, 'Questo messaggio è già partito.')} Se lo mandi di nuovo, lo ricevono due volte.`
                  : inParole(sendMut.error, 'Non so se è partito: la risposta non è arrivata. Chiudi e guarda in «Ultimi invii» prima di riprovare.')}
              </Errore>
            )}
          </div>
        </Sheet>
      )}
    </div>
  )
}

/** Chi riceve il messaggio, sul canale scelto. */
function raggiunte(p: PreviewResponse, channel: Channel): string {
  if (!p.count) return 'Nessuna cliente corrisponde a questa scelta.'
  if (!p.raggiungibili) {
    return channel === 'whatsapp'
      ? 'Nessuna si può raggiungere: o manca il numero, o WhatsApp è spento nelle Impostazioni.'
      : 'Nessuna di queste clienti ha un recapito per questo canale.'
  }
  const chi = p.raggiungibili === 1 ? 'Lo riceve 1 cliente' : `Lo ricevono ${p.raggiungibili} clienti`
  const come = channel === 'email' ? ' per email'
    : channel === 'whatsapp' ? ' su WhatsApp'
    : `: ${p.via_email} per email, ${p.via_whatsapp} su WhatsApp`
  const senza = p.count - p.raggiungibili
  return `${chi}${come}.` +
    (senza ? ` ${senza === 1 ? 'Un’altra non ha' : `Altre ${senza} non hanno`} un recapito per questo canale.` : '')
}

/** Un invio fatto, o in corso: quante l'hanno ricevuto e quante no. */
function Invio({ invio: i }: { invio: InvioMassa }) {
  const fatti = i.totale - i.da_inviare
  const esiti = [
    `${i.inviati} su ${i.totale} ${i.in_corso ? 'inviati finora' : 'inviati'}`,
    i.email > 0 && `${i.email} per email`,
    i.whatsapp > 0 && `${i.whatsapp} su WhatsApp`,
    i.saltati > 0 && `${i.saltati} senza recapito`,
  ].filter(Boolean).join(' · ')
  return (
    <div className="flex flex-col gap-1.5 border-b border-rule-soft last:border-0 pb-3 last:pb-0">
      <div className="flex items-baseline justify-between gap-3">
        <span className="text-sm text-foreground truncate">{i.canale === 'whatsapp' ? i.testo : i.oggetto}</span>
        <span className="text-[13px] text-ink-3 tabular-nums whitespace-nowrap">
          {format(parseISO(i.creato_il), 'd MMM, HH:mm', { locale: it })}
        </span>
      </div>
      {i.in_corso && (
        <div
          role="progressbar" aria-label="Avanzamento dell’invio"
          aria-valuemin={0} aria-valuemax={i.totale} aria-valuenow={fatti}
          className="h-1 bg-border"
        >
          <div className="h-full bg-primary transition-[width]" style={{ width: `${(fatti / Math.max(i.totale, 1)) * 100}%` }} />
        </div>
      )}
      <p className="text-[13px] text-muted-foreground tabular-nums">{esiti}</p>
      {i.errori > 0 && (
        <p className="text-[13px] text-danger">{clienti(i.errori)}: invio non riuscito. Il motivo è nel Registro messaggi.</p>
      )}
      {i.incerti > 0 && (
        <p className="text-[13px] text-danger">{clienti(i.incerti)}: l’invio si è interrotto, non si sa se è arrivato.</p>
      )}
    </div>
  )
}
