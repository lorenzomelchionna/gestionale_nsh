import { Fragment, useEffect, useRef, useState } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { format, formatDistanceToNowStrict, isSameDay, isThisYear, isToday, isYesterday } from 'date-fns'
import { it } from 'date-fns/locale'
import {
  MessageSquare, Send, ChevronLeft, AlertTriangle, Archive, ArchiveRestore, Loader2, Clock, User,
  Paperclip, Trash2, Bell,
} from 'lucide-react'
import { Link, useSearchParams } from 'react-router-dom'
import {
  getConversations, getConversation, replyToConversation, setConversationArchived,
  getChatStatus, getChatMedia, deleteConversation, linkConversationClient,
} from '@/services/api'
import { useAuthStore } from '@/store/authStore'
import Sheet from '@/components/ui/Sheet'
import type { ChatChannelStatus, ChatMedia, ChatMessage, Conversation } from '@/types'
import { PageHeader, EmptyState, NonCaricato, SkeletonList } from '@/components/ui'
import { testoErrore } from '@/utils/errori'
import clsx from 'clsx'
import { parseISO } from '@/utils/ora'

// Oltre, Twilio rifiuta il messaggio.
const MAX_RISPOSTA = 1600

function giornoMessaggio(istante: string) {
  const d = parseISO(istante)
  if (isToday(d)) return 'Oggi'
  if (isYesterday(d)) return 'Ieri'
  return format(d, isThisYear(d) ? 'EEEE d MMMM' : 'EEEE d MMMM yyyy', { locale: it })
}

export default function ChatPage() {
  const qc = useQueryClient()
  // `?c=ID` apre quella conversazione: è dove porta il clic su una notifica.
  const [searchParams, setSearchParams] = useSearchParams()
  const [selectedId, setSelectedId] = useState<number | null>(() => {
    const c = Number(searchParams.get('c'))
    return Number.isInteger(c) && c > 0 ? c : null
  })
  useEffect(() => {
    const c = Number(searchParams.get('c'))
    if (Number.isInteger(c) && c > 0) {
      setSelectedId(c)
      setSearchParams({}, { replace: true })
    }
  }, [searchParams, setSearchParams])
  // Archiving used to be a one-way door: one click, no confirmation, and no
  // way to see an archived thread again until the client wrote back. On
  // 2026-09-23 both of the salon's conversations went that way and the page
  // looked wiped — every message was still in the database.
  const [showArchived, setShowArchived] = useState(false)

  const elenco = useQuery({
    queryKey: ['conversations', showArchived],
    queryFn: () => getConversations(showArchived),
    // New messages arrive by webhook, so the list has to poll to notice them.
    // `useChatAlerts` also refreshes it the moment it sees a new message.
    refetchInterval: 10_000,
  })

  const { data: conversations = [], isLoading } = elenco

  // Il testo lasciato a metà, per conversazione.
  const bozze = useRef<Record<number, string>>({})

  const { data: status } = useQuery({
    queryKey: ['chat-status'],
    queryFn: getChatStatus,
    staleTime: 5 * 60_000,
  })

  const invalidate = () => {
    qc.invalidateQueries({ queryKey: ['conversations'] })
    qc.invalidateQueries({ queryKey: ['chat-unread'] })
  }

  return (
    <div className="space-y-5 lg:space-y-0 lg:h-full lg:flex lg:flex-col">
      {/* On phones the thread replaces the list, so the header only belongs to
          the list view. */}
      <div className={clsx(selectedId !== null && 'hidden lg:block')}>
        <PageHeader
          title="Messaggi WhatsApp"
          subtitle={conversations.length ? `${conversations.length} conversazioni` : undefined}
        />
      </div>

      {status && !status.is_live && (
        <div className={clsx('mt-4 lg:mt-5', selectedId !== null && 'hidden lg:block')}>
          <NotLiveBanner mode={status.mode} />
        </div>
      )}

      <div className={clsx(selectedId !== null && 'hidden lg:block')}>
        <NotificationsPrompt />
      </div>

      <div className="lg:flex lg:flex-1 lg:min-h-0 lg:gap-4 lg:mt-5">
        {/* Conversation list */}
        <div
          className={clsx(
            'lg:w-80 lg:shrink-0 lg:overflow-y-auto',
            selectedId !== null && 'hidden lg:block'
          )}
        >
          <div className="flex border border-border mb-3" role="tablist">
            {([false, true] as const).map(archiviate => (
              <button
                key={String(archiviate)}
                type="button"
                role="tab"
                aria-selected={showArchived === archiviate}
                onClick={() => { setShowArchived(archiviate); setSelectedId(null) }}
                className={clsx(
                  'flex-1 py-2 font-heading text-[11px] uppercase tracking-[0.08em] transition-colors',
                  showArchived === archiviate
                    ? 'bg-foreground/[0.06] text-foreground'
                    : 'text-ink-3 hover:text-foreground'
                )}
              >
                {archiviate ? 'Archiviate' : 'In corso'}
              </button>
            ))}
          </div>

          {isLoading ? (
            <SkeletonList rows={4} />
          ) : !elenco.data ? (
            <NonCaricato query={elenco} />
          ) : conversations.length === 0 ? (
            <div className="card">
              <EmptyState
                icon={showArchived ? Archive : MessageSquare}
                title={showArchived ? 'Nessuna conversazione archiviata' : 'Nessun messaggio'}
                description={
                  showArchived
                    ? 'Le conversazioni archiviate compaiono qui, e da qui si riportano in lista.'
                    : 'Le conversazioni WhatsApp dei clienti compaiono qui.'
                }
              />
            </div>
          ) : (
            /* One ruled sheet rather than a stack of floating cards: the list
               of open threads is a register page like every other. */
            <div className="panel divide-y divide-rule-soft">
              {conversations.map(c => (
                <ConversationRow
                  key={c.id}
                  conversation={c}
                  active={c.id === selectedId}
                  onClick={() => setSelectedId(c.id)}
                />
              ))}
            </div>
          )}
        </div>

        {/* Thread */}
        <div className={clsx('lg:flex-1 lg:min-w-0', selectedId === null && 'hidden lg:block')}>
          {selectedId === null ? (
            <div className="card h-full hidden lg:flex items-center justify-center">
              <EmptyState
                icon={MessageSquare}
                title="Seleziona una conversazione"
                description="Scegli un cliente dall'elenco per leggere e rispondere."
              />
            </div>
          ) : (
            // `key`: niente di quello che si stava facendo su una cliente
            // (testo, conferme aperte, errori) deve passare a un'altra.
            <Thread
              key={selectedId}
              conversationId={selectedId}
              bozze={bozze.current}
              onBack={() => setSelectedId(null)}
              onChanged={invalidate}
            />
          )}
        </div>
      </div>
    </div>
  )
}

/**
 * Shown until the salon's own number is registered with Meta.
 *
 * Everything on this page works, but messages only travel to and from numbers
 * that joined the Twilio sandbox — so without this an answered thread would
 * look delivered when the client never received anything.
 */
function NotLiveBanner({ mode }: { mode: ChatChannelStatus['mode'] }) {
  return (
    <div className="flex items-start gap-2.5 border border-primary bg-primary/10 px-4 py-3">
      <AlertTriangle className="w-4 h-4 text-primary shrink-0 mt-0.5" />
      <div className="min-w-0 text-[13px]">
        <p className="kicker text-primary-dark leading-relaxed">
          Numero WhatsApp da configurare — canale non ancora attivo
        </p>
        <p className="text-muted-foreground mt-1.5">
          {mode === 'not_configured'
            ? 'Twilio non è configurato: i messaggi inviati da qui vengono solo registrati, non recapitati.'
            : 'È in uso il numero di prova Twilio: i messaggi raggiungono solo i telefoni che hanno inviato il codice di adesione, non i clienti reali.'}
          {' '}La chat resta utilizzabile per le prove; diventerà operativa quando
          il numero del salone sarà migrato su WhatsApp Business.
        </p>
      </div>
    </div>
  )
}

function ConversationRow({ conversation: c, active, onClick }: {
  conversation: Conversation
  active: boolean
  onClick: () => void
}) {
  return (
    <button
      onClick={onClick}
      className={clsx(
        'w-full text-left px-3.5 py-3 flex items-start gap-3 border-l-2 transition-colors',
        active
          ? 'border-l-primary bg-primary/10'
          : 'border-l-transparent hover:bg-foreground/[0.05]'
      )}
    >
      <div className="w-9 h-9 border border-border flex items-center justify-center shrink-0">
        <span className="font-heading text-[13px] tracking-[0.06em] text-primary-dark">
          {c.display_name.slice(0, 2).toUpperCase()}
        </span>
      </div>
      <div className="min-w-0 flex-1">
        <div className="flex items-baseline justify-between gap-2">
          <p className="font-heading text-[16px] text-foreground truncate">{c.display_name}</p>
          {c.last_message_at && (
            <span className="text-[11px] text-ink-3 shrink-0 tabular-nums">
              {isToday(parseISO(c.last_message_at))
                ? format(parseISO(c.last_message_at), 'HH:mm')
                : format(parseISO(c.last_message_at), 'd MMM', { locale: it })}
            </span>
          )}
        </div>
        {c.last_message_preview && (
          <p className="text-[13px] text-muted-foreground truncate mt-0.5">
            {c.last_message_preview}
          </p>
        )}
      </div>
      {c.unread_count > 0 && (
        <span className="shrink-0 text-[13px] font-semibold text-danger tabular-nums">
          {c.unread_count > 9 ? '9+' : c.unread_count}
        </span>
      )}
    </button>
  )
}

function Thread({ conversationId, bozze, onBack, onChanged }: {
  conversationId: number
  bozze: Record<number, string>
  onBack: () => void
  onChanged: () => void
}) {
  const qc = useQueryClient()
  const [draft, setTesto] = useState(bozze[conversationId] ?? '')
  const setDraft = (testo: string) => {
    bozze[conversationId] = testo
    setTesto(testo)
  }
  const bottomRef = useRef<HTMLDivElement>(null)

  const convQ = useQuery({
    queryKey: ['conversation', conversationId],
    queryFn: () => getConversation(conversationId),
    refetchInterval: 10_000,
  })

  const { data: conv, isLoading } = convQ

  // I messaggi più vecchi, chiesti a mano. `convQ` rilegge gli ultimi ogni
  // pochi secondi: questi restano com'erano, e davanti.
  const [vecchi, setVecchi] = useState<{ messaggi: ChatMessage[]; altri: boolean } | null>(null)
  const primoRecente = conv?.messages[0]?.id
  const messaggi = [
    ...(vecchi?.messaggi.filter(m => primoRecente == null || m.id < primoRecente) ?? []),
    ...(conv?.messages ?? []),
  ]
  const vecchiMut = useMutation({
    mutationFn: () => getConversation(conversationId, messaggi[0]?.id),
    onSuccess: pagina => setVecchi({
      messaggi: [...pagina.messages, ...messaggi],
      altri: pagina.altri_messaggi,
    }),
  })

  // Opening the thread clears its unread badge server-side; refresh the list.
  useEffect(() => { if (conv) onChanged() }, [conv?.id])

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ block: 'end' })
  }, [conv?.messages[conv.messages.length - 1]?.id])

  const replyMut = useMutation({
    mutationFn: (body: string) => replyToConversation(conversationId, body),
    // Mentre parte non è più una bozza: cambiando conversazione e tornando
    // non deve ricomparire da mandare. Se non parte, torna.
    onMutate: () => { delete bozze[conversationId] },
    onError: (_, body) => { bozze[conversationId] ??= body },
    onSuccess: (_, body) => {
      if (bozze[conversationId]?.trim() === body) delete bozze[conversationId]
      setTesto(t => (t.trim() === body ? '' : t))
      qc.invalidateQueries({ queryKey: ['conversation', conversationId] })
      onChanged()
    },
  })

  // One toggle both ways: archive from the open list, bring back from the
  // archived one.
  const archiveMut = useMutation({
    mutationFn: (archived: boolean) => setConversationArchived(conversationId, archived),
    onSuccess: () => {
      // The thread too, not just the lists: with the global 30s staleTime a
      // thread reopened right after would show its old archived state, and
      // the wrong button.
      qc.invalidateQueries({ queryKey: ['conversation', conversationId] })
      onBack()
      onChanged()
    },
  })

  // Più schede col numero (un doppione, o il fisso di casa): il nome non si
  // sceglie da solo. Senza collegamento la scelta si apre da sé; con, resta
  // a portata di «cambia» per correggere un errore.
  const schede = conv?.schede_stesso_numero ?? []
  const [sceltaAperta, setSceltaAperta] = useState(false)
  const linkMut = useMutation({
    mutationFn: (clientId: number) => linkConversationClient(conversationId, clientId),
    onSuccess: (aggiornata) => {
      qc.setQueryData(['conversation', conversationId], aggiornata)
      setSceltaAperta(false)
      onChanged()
    },
  })

  // Cancellare è per sempre, quindi solo l'admin e sempre dopo una conferma;
  // per togliere una chat dalla lista c'è già «Archivia», che si annulla.
  const isAdmin = useAuthStore(s => s.user?.role === 'admin')
  const [confirmDelete, setConfirmDelete] = useState(false)
  const deleteMut = useMutation({
    mutationFn: () => deleteConversation(conversationId),
    onSuccess: () => {
      qc.removeQueries({ queryKey: ['conversation', conversationId] })
      setConfirmDelete(false)
      onBack()
      onChanged()
    },
  })

  if (isLoading) return <SkeletonList rows={3} />
  if (!conv) return <NonCaricato query={convQ} />

  const windowOpen = conv.can_reply_freely
  const expiresIn = conv.window_expires_at
    ? formatDistanceToNowStrict(parseISO(conv.window_expires_at), { locale: it })
    : null

  const send = (e: React.FormEvent) => {
    e.preventDefault()
    const body = draft.trim()
    if (body && !replyMut.isPending) replyMut.mutate(body)
  }

  return (
    <div className="card flex flex-col lg:h-full min-h-[60vh]">
      {/* Thread header */}
      <div className="band flex items-center gap-2 px-3 py-2 shrink-0">
        <button onClick={onBack} className="btn-icon lg:hidden -ml-1" aria-label="Torna all'elenco">
          <ChevronLeft className="w-5 h-5" />
        </button>
        <div className="min-w-0 flex-1">
          <p className="font-heading text-[18px] text-foreground truncate">{conv.display_name}</p>
          <p className="text-[11px] text-ink-3 tabular-nums">
            {conv.phone}
            {/* Il nome sopra è quello della scheda quando c'è; quello che la
                persona si è data su WhatsApp resta visibile qui, perché è il
                nome con cui lei si presenta — e aiuta a capire se la scheda
                collegata è quella giusta. Senza scheda, il nome sopra è già questo. */}
            {conv.client_id && conv.contact_name && conv.contact_name !== conv.display_name && (
              <span> · su WhatsApp «{conv.contact_name}»</span>
            )}
            {!conv.client_id && conv.contact_name && <span> · nome dal profilo WhatsApp</span>}
            {conv.client_id && schede.length > 1 && (
              <>
                {' · '}
                <button
                  type="button"
                  onClick={() => setSceltaAperta(v => !v)}
                  className="underline underline-offset-2 hover:text-foreground"
                >
                  numero su {schede.length} schede, cambia
                </button>
              </>
            )}
          </p>
        </div>
        {conv.client_id && (
          <Link
            to={`/admin/clients/${conv.client_id}`}
            className="btn-icon"
            title="Apri scheda cliente"
          >
            <User className="w-[18px] h-[18px]" />
          </Link>
        )}
        {conv.is_archived ? (
          <button
            onClick={() => archiveMut.mutate(false)}
            className="btn-secondary btn-sm"
            title="Riporta la conversazione fra quelle in corso"
          >
            <ArchiveRestore className="w-4 h-4" />
            Riporta in lista
          </button>
        ) : (
          <button
            onClick={() => archiveMut.mutate(true)}
            className="btn-icon"
            title="Archivia conversazione"
            aria-label="Archivia conversazione"
          >
            <Archive className="w-[18px] h-[18px]" />
          </button>
        )}
        {isAdmin && (
          <button
            onClick={() => setConfirmDelete(true)}
            className="btn-icon hover:text-danger"
            title="Elimina conversazione"
            aria-label="Elimina conversazione"
          >
            <Trash2 className="w-[18px] h-[18px]" />
          </button>
        )}
      </div>

      {((!conv.client_id && schede.length > 1) || sceltaAperta) && (
        <div className="border-b border-rule bg-warning/15 px-3 py-2.5 text-[13px] space-y-2 shrink-0">
          <p className="text-foreground">
            Questo numero è su <strong>{schede.length} schede</strong>. Chi sta scrivendo?
          </p>
          <div className="flex flex-wrap gap-1.5">
            {schede.map(s => (
              <button
                key={s.id}
                type="button"
                onClick={() => linkMut.mutate(s.id)}
                disabled={linkMut.isPending || s.id === conv.client_id}
                className={clsx('btn-sm', s.id === conv.client_id ? 'btn-primary' : 'btn-secondary')}
              >
                {/* Il numero di scheda: un doppione ha lo stesso nome, e
                    senza non si saprebbe quale dei due si sta scegliendo. */}
                {s.nome} <span className="opacity-60 tabular-nums">#{s.id}</span>
              </button>
            ))}
          </div>
          <p className="text-[12px] text-muted-foreground">
            Se sono la stessa persona è un doppione: apri una delle schede
            {schede.map((s, i) => (
              <span key={s.id}>
                {i === 0 ? ' (' : ', '}
                <Link to={`/admin/clients/${s.id}`} className="underline underline-offset-2">{s.nome} #{s.id}</Link>
                {i === schede.length - 1 ? ')' : ''}
              </span>
            ))}
            {isAdmin ? ' e usa «Unisci duplicato»: la chat prende il nome da sola.' : ' e chiedi all\'amministratore di unirle.'}
          </p>
          {linkMut.isError && (
            <p role="alert" className="text-danger">Collegamento non riuscito. Riprova.</p>
          )}
        </div>
      )}

      {confirmDelete && (
        <Sheet
          onClose={() => setConfirmDelete(false)}
          title="Eliminare la conversazione?"
          footer={
            <>
              <button type="button" onClick={() => setConfirmDelete(false)} className="btn-secondary btn-sm">
                Annulla
              </button>
              <button
                type="button"
                onClick={() => deleteMut.mutate()}
                disabled={deleteMut.isPending}
                className="btn-danger btn-sm"
              >
                {deleteMut.isPending ? 'Eliminazione...' : 'Elimina'}
              </button>
            </>
          }
        >
          <div className="space-y-3 text-sm text-foreground">
            <p>
              La conversazione con <strong>{conv.display_name}</strong> e tutti i
              suoi messaggi spariscono dal gestionale.
              Non si può annullare.
            </p>
            <p className="text-muted-foreground">
              Per toglierla solo dalla lista usa «Archivia»: si riporta indietro
              quando vuoi. Se la persona riscrive, riparte una conversazione nuova.
            </p>
            {deleteMut.isError && (
              <p role="alert" className="text-[13px] text-danger bg-danger/10 px-3 py-2.5">
                Eliminazione non riuscita. Riprova.
              </p>
            )}
          </div>
        </Sheet>
      )}

      {/* Messages */}
      <div className="flex-1 overflow-y-auto p-4 space-y-2.5 min-h-0">
        {(vecchi ? vecchi.altri : conv.altri_messaggi) && (
          <div className="text-center">
            <button
              type="button"
              onClick={() => vecchiMut.mutate()}
              disabled={vecchiMut.isPending}
              className="btn-secondary btn-sm"
            >
              {vecchiMut.isPending ? 'Carico…' : 'Mostra messaggi precedenti'}
            </button>
            {vecchiMut.isError && (
              <p role="alert" className="text-[13px] text-danger mt-2">Non sono arrivati. Riprova.</p>
            )}
          </div>
        )}
        {messaggi.map((m, i) => (
          <Fragment key={m.id}>
            {!isSameDay(parseISO(m.created_at), parseISO(messaggi[i - 1]?.created_at ?? '')) && (
              <p className="text-center text-[11px] text-ink-3 py-1">{giornoMessaggio(m.created_at)}</p>
            )}
            <Message message={m} />
          </Fragment>
        ))}
        <div ref={bottomRef} />
      </div>

      {/* Composer */}
      <div className="border-t border-rule p-3 shrink-0">
        {windowOpen ? (
          <>
            <form onSubmit={send} className="flex items-end gap-2">
              <textarea
                className="input flex-1 resize-none"
                rows={1}
                maxLength={MAX_RISPOSTA}
                placeholder="Scrivi una risposta..."
                value={draft}
                onChange={e => setDraft(e.target.value)}
                onKeyDown={e => {
                  if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(e) }
                }}
              />
              <button
                type="submit"
                disabled={!draft.trim() || replyMut.isPending}
                className="btn-primary !px-3 shrink-0"
                aria-label="Invia"
              >
                {replyMut.isPending
                  ? <Loader2 className="w-4 h-4 animate-spin" />
                  : <Send className="w-4 h-4" />}
              </button>
            </form>
            {expiresIn && (
              <p className="flex items-center gap-1.5 text-[11px] text-ink-3 tabular-nums mt-2">
                <Clock className="w-3 h-3" />
                Puoi rispondere liberamente per altre {expiresIn}
              </p>
            )}
          </>
        ) : (
          <div className="flex items-start gap-2.5 border border-primary bg-primary/10 px-3 py-2.5 text-[13px] text-muted-foreground">
            <AlertTriangle className="w-4 h-4 text-primary shrink-0 mt-0.5" />
            <p>
              Finestra di risposta chiusa. WhatsApp permette messaggi liberi solo entro
              24 ore dall'ultimo messaggio del cliente: oltre, servono i template
              approvati da Meta.
            </p>
          </div>
        )}
        {replyMut.isError && (
          <p role="alert" className="text-[13px] text-danger mt-2">
            {testoErrore(replyMut.error, 'Invio non riuscito. Riprova.')}
          </p>
        )}
      </div>
    </div>
  )
}

/**
 * Who said what is carried by the ground and the side of the sheet, not by a
 * bubble: ours is printed on the dark chrome, theirs on the tinted band.
 */
function Message({ message: m }: { message: ChatMessage }) {
  const mine = m.direction === 'outbound'
  return (
    <div className={clsx('flex', mine ? 'justify-end' : 'justify-start')}>
      <div
        className={clsx(
          'max-w-[85%] sm:max-w-[70%] px-3.5 py-2',
          mine
            ? 'bg-chrome text-on-chrome'
            : 'bg-band border border-border text-foreground'
        )}
      >
        {(m.media ?? []).map(a => (
          <Attachment key={a.index} messageId={m.id} media={a} />
        ))}
        {m.body && <p className="text-sm whitespace-pre-wrap break-words">{m.body}</p>}
        <div
          className={clsx(
            'flex items-center gap-1.5 mt-1 text-[10px] tabular-nums',
            mine ? 'text-chrome-dim justify-end' : 'text-ink-3'
          )}
        >
          <span>{format(parseISO(m.created_at), 'HH:mm')}</span>
          {m.status === 'failed' && (
            <span className="border border-danger bg-surface px-1 font-semibold text-danger">
              non arrivato
            </span>
          )}
        </div>
        {/* Il motivo solo quando è scritto per chi legge: «63016: …». */}
        {m.status === 'failed' && /^\d+: /.test(m.error ?? '') && (
          <p className="text-[11px] text-chrome-dim text-right mt-0.5">{m.error!.replace(/^\d+: /, '')}</p>
        )}
      </div>
    </div>
  )
}

/**
 * Una foto, un vocale, un video o un documento arrivato su WhatsApp.
 *
 * Il file passa dal backend come blob e si mostra da un URL locale: un <img>
 * che puntasse all'API non porterebbe il token, e quello di Twilio vuole le
 * credenziali dell'account.
 */
function Attachment({ messageId, media }: { messageId: number; media: ChatMedia }) {
  const { data: blob, isLoading, isError } = useQuery({
    queryKey: ['chat-media', messageId, media.index],
    queryFn: () => getChatMedia(messageId, media.index),
    // Un allegato non cambia: una volta preso, non si richiede.
    staleTime: Infinity,
    retry: 1,
  })
  const [url, setUrl] = useState<string | null>(null)
  useEffect(() => {
    if (!blob) return
    const u = URL.createObjectURL(blob)
    setUrl(u)
    return () => URL.revokeObjectURL(u)
  }, [blob])

  const tipo = media.content_type.split('/')[0]

  if (isError) {
    return (
      <p className="text-[13px] italic text-ink-3 py-1 flex items-center gap-1.5">
        <Paperclip className="w-3.5 h-3.5" /> Allegato non disponibile
      </p>
    )
  }
  if (isLoading || !url) {
    return (
      <p className="text-[13px] text-ink-3 py-1 flex items-center gap-1.5">
        <Loader2 className="w-3.5 h-3.5 animate-spin" /> Caricamento allegato…
      </p>
    )
  }
  if (tipo === 'image') {
    return (
      <a href={url} target="_blank" rel="noreferrer" className="block my-1">
        <img src={url} alt="Foto ricevuta su WhatsApp" className="max-h-72 max-w-full object-contain" />
      </a>
    )
  }
  if (tipo === 'audio') {
    // Il link sotto non è ridondante: i vocali di WhatsApp sono .ogg, e non
    // tutti i browser (Safari, prima della 18.4) li riproducono.
    return (
      <div className="my-1 flex flex-col gap-1">
        <audio controls src={url} className="w-64 max-w-full" />
        <a href={url} download={`vocale-${messageId}.ogg`} className="text-[12px] underline opacity-80">
          Scarica il vocale
        </a>
      </div>
    )
  }
  if (tipo === 'video') {
    return <video controls src={url} className="my-1 max-h-72 max-w-full" />
  }
  return (
    <a
      href={url}
      download={`allegato-${messageId}`}
      className="my-1 inline-flex items-center gap-1.5 text-sm underline"
    >
      <Paperclip className="w-4 h-4" /> Apri l'allegato
    </a>
  )
}

/**
 * Il permesso per le notifiche del computer. Il browser lo chiede solo dopo
 * un clic, quindi serve un pulsante; si vede finché non si è scelto, e dopo
 * un «blocca» dice dove si riattiva, perché da qui non si può più chiedere.
 */
function NotificationsPrompt() {
  const supportate = typeof window !== 'undefined' && 'Notification' in window
  const [permesso, setPermesso] = useState(supportate ? Notification.permission : 'denied')
  if (!supportate || permesso === 'granted') return null

  if (permesso === 'denied') {
    return (
      <p className="mt-4 text-[13px] text-ink-3 flex items-center gap-2">
        <Bell className="w-4 h-4 shrink-0" />
        Notifiche bloccate in questo browser: si riattivano dalle impostazioni
        del sito (il lucchetto accanto all'indirizzo).
      </p>
    )
  }
  return (
    <div className="mt-4 flex flex-wrap items-center gap-3 border border-primary/40 bg-primary/[0.06] px-4 py-3">
      <Bell className="w-4 h-4 text-primary-dark shrink-0" />
      <p className="text-[13px] text-foreground flex-1 min-w-[12rem]">
        Attiva le notifiche per sapere quando arriva un messaggio, anche con il
        gestionale in un'altra scheda.
      </p>
      <button
        type="button"
        className="btn-secondary btn-sm"
        onClick={() => { void Notification.requestPermission().then(setPermesso) }}
      >
        Attiva notifiche
      </button>
    </div>
  )
}
