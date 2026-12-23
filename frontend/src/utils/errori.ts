/**
 * Il testo da mostrare quando una richiesta fallisce.
 *
 * `detail` può essere una frase scritta da noi o, per i 422, l'elenco di
 * oggetti di Pydantic: metterlo nella pagina così com'è interrompe React e
 * cancella quello che la persona aveva scritto.
 */
export const RETE_ASSENTE = 'Non riusciamo a collegarci. Controlla la connessione e riprova.'
export const SERVIZIO_GIU = 'Il servizio non risponde in questo momento. Riprova fra qualche minuto.'

const CAMPI: Record<string, string> = {
  phone: 'Il numero di telefono non sembra valido. Scrivilo come 333 123 4567.',
  birth_date: 'La data di nascita non è valida. Controlla il giorno e l\'anno.',
  email: 'L\'indirizzo email non è valido. Controlla di averlo scritto bene.',
  password: 'La password è troppo corta.',
  new_password: 'La nuova password è troppo corta.',
  first_name: 'Controlla il nome.',
  last_name: 'Controlla il cognome.',
  whatsapp_booking_message: 'Conferma WhatsApp: fra parentesi graffe si possono scrivere solo {nome}, {data}, {ora} e {collaboratore}.',
  whatsapp_reminder_message: 'Promemoria WhatsApp: fra parentesi graffe si possono scrivere solo {nome}, {data}, {ora} e {collaboratore}.',
  body: 'Il testo è troppo lungo: al massimo 1600 caratteri.',
}

interface ErroreHttp {
  response?: { status?: number; data?: { detail?: unknown; motivo?: string } }
}

/** Lo stato HTTP; `undefined` se il server non ha risposto affatto. */
export const statoErrore = (err: unknown) => (err as ErroreHttp)?.response?.status

/** Perché il server ha detto di no, quando lo stato da solo non basta. */
export const motivoErrore = (err: unknown) => (err as ErroreHttp)?.response?.data?.motivo

export function testoErrore(err: unknown, predefinito: string): string {
  const risposta = (err as ErroreHttp)?.response
  // axios mette `request` sugli errori di rete; un errore del nostro codice
  // non ce l'ha, e dare la colpa alla connessione sarebbe falso.
  if (!risposta) return (err as { request?: unknown })?.request ? RETE_ASSENTE : predefinito
  if ((risposta.status ?? 0) >= 500) return SERVIZIO_GIU

  const detail = risposta.data?.detail
  if (typeof detail === 'string' && detail) return detail
  if (Array.isArray(detail)) {
    const messaggi = detail
      .map(d => CAMPI[String((d as { loc?: unknown[] })?.loc?.slice(-1)[0])])
      .filter(Boolean)
    return [...new Set(messaggi)].join(' ') || 'Alcuni dati non sono validi. Controlla i campi.'
  }
  return predefinito
}
