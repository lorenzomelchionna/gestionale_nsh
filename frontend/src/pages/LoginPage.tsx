import { useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { AlertCircle, Eye, EyeOff, Loader2 } from 'lucide-react'
import clsx from 'clsx'
import { useAuthStore } from '@/store/authStore'
import { useClientAuth } from '@/components/layout/BookingLayout'
import { clearTokens, getMe, setTokens } from '@/services/api'
import Logo from '@/components/ui/Logo'
import { INDIRIZZO, TELEFONO } from '@/config/business'
import { VERSIONE } from '@/config/version'
import {
  signIn, clientRegister, verifyEmail, resendVerificationCode,
  verifyPhone, resendPhoneCode, changePhone, clientForgotPassword,
} from '@/services/publicApi'
import { telefonoLeggibile } from '@/utils/telefono'
import { MIN_PASSWORD } from '@/config/password'
import { statoErrore, testoErrore } from '@/utils/errori'


/** Filtra il `next` della query prima di passarlo a `navigate()`.
 *
 *  Il parametro serve a riprendere una prenotazione interrotta, ma arriva
 *  dall'URL, cioè da chiunque sappia scrivere un link. Senza controllo,
 *  `?next=//sito-cattivo` portava fuori dominio **subito dopo** aver
 *  inserito le credenziali: è l'aggancio classico per una pagina che imita
 *  il salone e richiede di nuovo la password.
 *
 *  Passano solo i percorsi interni. `//` è la parte che si dimentica: per il
 *  browser `//host` è un URL assoluto con lo schema corrente, non un
 *  percorso — e così `/\host`, che alcuni browser normalizzano allo stesso
 *  modo. Un controllo che si limitasse a «inizia con /» li lascerebbe
 *  passare entrambi. */
function destinazioneInterna(valore: string | null): string | null {
  if (!valore) return null
  if (!valore.startsWith('/')) return null
  if (valore.startsWith('//') || valore.startsWith('/\\')) return null
  return valore
}

type Mode = 'signin' | 'register' | 'verify' | 'verify-phone' | 'forgot'

// Caps the date picker so a future birthday cannot be chosen at all, rather
// than being rejected only once the form is submitted.
const TODAY = new Date().toISOString().slice(0, 10)
// L'anno scritto a metà (0199) è l'errore più comune in questo campo.
const PRIMA_DATA = `${new Date().getFullYear() - 119}-01-01`

const TITLES: Record<Mode, { title: string; sub: string }> = {
  signin: { title: 'Accesso riservato', sub: 'Inserisci le tue credenziali.' },
  register: { title: 'Crea il tuo account', sub: 'Bastano nome, telefono ed email.' },
  verify: { title: 'Conferma il tuo indirizzo', sub: 'Abbiamo mandato sei cifre alla tua email.' },
  // Secondo passo, dopo l'indirizzo: stesso schermo di prima (VerifyForm),
  // testo diverso e un altro paio di funzioni dietro i bottoni.
  'verify-phone': { title: 'Conferma il tuo numero', sub: 'Abbiamo mandato sei cifre su WhatsApp.' },
  forgot: { title: 'Password dimenticata', sub: 'Ti mandiamo per email un link per sceglierne una nuova.' },
}

/**
 * One door for staff and clients.
 *
 * Which of the two someone is comes back from the server, not from a choice
 * they make here — asking "are you staff or a customer?" is a question only the
 * system can answer, and getting it wrong would just be a confusing error.
 *
 * Registration creates portal accounts only. Staff logins are issued by the
 * admin from "Team e accessi", so there is nothing to choose between.
 */
export default function LoginPage() {
  const [params] = useSearchParams()
  const [mode, setMode] = useState<Mode>(
    params.get('registrati') !== null ? 'register'
      // Dalla pagina del reset, quando il link è scaduto: si riparte da qui.
      : params.get('password-dimenticata') !== null ? 'forgot'
      : 'signin'
  )
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [confirmPassword, setConfirmPassword] = useState('')
  const [showPassword, setShowPassword] = useState(false)
  const [form, setForm] = useState({
    first_name: '', last_name: '', phone: '', birth_date: '',
  })
  // L'indirizzo con cui è stata fatta la registrazione qui sopra: i dati del
  // modulo valgono solo per quello, non per chi entra dopo con un altro.
  const [registrata, setRegistrata] = useState<string | null>(null)
  const [code, setCode] = useState('')
  // Il numero a cui è partito il codice WhatsApp, da scrivere sullo schermo:
  // il 2 ottobre una cliente col numero sbagliato aspettava un codice che
  // intanto leggeva un estraneo, e la schermata non diceva dove era andato.
  const [phoneSent, setPhoneSent] = useState<string | null>(null)
  const [notice, setNotice] = useState('')
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)

  const { login: staffLogin } = useAuthStore()
  const { login: clientLogin } = useClientAuth()
  const navigate = useNavigate()

  // Where to land after signing in — set when the portal bounced someone here
  // mid-booking, so they resume instead of restarting.
  const next = destinazioneInterna(params.get('next'))
  // Rimandata qui dal portale perché la sessione non si poteva più rinnovare
  // (vedi `publicApi`): lo si dice, altrimenti sembra di essere stati
  // buttati fuori senza motivo nel mezzo di una prenotazione.
  const sessioneScaduta = params.get('sessione') === 'scaduta'

  const handleSignIn = async (e: React.FormEvent) => {
    e.preventDefault()
    setError('')
    setLoading(true)
    try {
      const tokens = await signIn(email, password)
      if (tokens.audience === 'staff') {
        setTokens(tokens)
        try {
          staffLogin(tokens, await getMe())
        } catch (err) {
          // Entrata a metà: senza questo i token resterebbero salvati.
          clearTokens()
          throw err
        }
        navigate('/admin')
      } else {
        clientLogin(tokens.access_token, email, tokens.refresh_token)
        navigate(next || '/booking')
      }
    } catch (err) {
      const res = (err as {
        response?: { status?: number; data?: { detail?: unknown; phone?: string | null } }
      })?.response
      const detail = res?.data?.detail
      const bassa = typeof detail === 'string' ? detail.toLowerCase() : ''
      // La password era giusta, manca uno dei due passi. "telefono" prima
      // di "verificat" perché entrambi i messaggi del backend contengono
      // "verificat[o]" — un controllo solo su quello manderebbe sempre alla
      // schermata dell'email, anche quando è il telefono a mancare.
      if (res?.status === 403 && bassa.includes('telefono')) {
        setMode('verify-phone')
        setPhoneSent(res?.data?.phone ?? null)
        setNotice('Ti abbiamo mandato un codice su WhatsApp.')
        resendPhoneCode(email).catch(() => {})
      } else if (res?.status === 403 && bassa.includes('verificat')) {
        setMode('verify')
        setNotice('Ti abbiamo inviato un codice. Controlla la tua email.')
        resendVerificationCode(email).catch(() => {})
      } else if (bassa === 'account disabilitato') {
        setError('Questo account è disattivato. Contatta il salone.')
      } else if (res?.status === 401) {
        setError('Email o password non validi')
      } else {
        // Rete, server giù, troppi tentativi: dire «password sbagliata» la
        // manderebbe a reimpostarne una che va benissimo.
        setError(testoErrore(err, 'Accesso non riuscito. Riprova fra poco.'))
      }
    } finally {
      setLoading(false)
    }
  }

  const handleRegister = async (e: React.FormEvent) => {
    e.preventDefault()
    setError('')
    // Checked here and not on the server: the second field exists to catch a
    // typo at the keyboard, and the server only ever receives one password.
    if (password.length < MIN_PASSWORD) {
      // Controllato anche qui, non solo dal server: il 422 di Pydantic arriva
      // in inglese e non dice quanti caratteri mancano.
      setError(`La password deve essere di almeno ${MIN_PASSWORD} caratteri.`)
      return
    }
    if (password !== confirmPassword) {
      setError('Le due password non coincidono. Controlla di averle scritte uguali.')
      return
    }
    const cifre = form.phone.replace(/\D/g, '')
    if (cifre.length < 8 || cifre.length > 15) {
      setError('Il numero di telefono non sembra valido. Scrivilo come 333 123 4567.')
      return
    }
    setLoading(true)
    try {
      const result = await clientRegister({ ...form, email, password })
      // No session yet: the account exists but the address is unproven.
      setRegistrata(email)
      setMode('verify')
      if (result.email_sent) {
        setNotice(`Abbiamo inviato un codice a ${email}.`)
      } else {
        // The account was created but the mail did not leave. Saying "check
        // your inbox" here would send someone to wait for nothing.
        setNotice('')
        setError(
          'Il tuo account è stato creato, ma non siamo riusciti a inviare il codice. ' +
          'Riprova fra poco con "Invia un nuovo codice", oppure contatta il salone.'
        )
      }
    } catch (err) {
      setError(testoErrore(err, 'Errore durante la registrazione'))
    } finally {
      setLoading(false)
    }
  }

  const handleVerify = async (e: React.FormEvent) => {
    e.preventDefault()
    setError('')
    setLoading(true)
    try {
      const result = await verifyEmail(
        email, code.trim(),
        // Una password più corta è di prima che ci fosse il minimo: il server
        // la rifiuterebbe insieme al codice, e quella che ha va già bene.
        password.length < MIN_PASSWORD ? undefined
          : { password, ...(registrata === email ? form : {}) },
      )
      if ('access_token' in result) {
        // Un account che aveva già il telefono verificato — registrato prima
        // che questo passo esistesse, o già completato — entra subito, come
        // succedeva sempre prima di questa funzionalità.
        finishSignIn(result.access_token, result.refresh_token)
        return
      }
      // L'indirizzo è confermato, ma la sessione arriva solo dopo anche il
      // telefono: il codice per quel passo è già partito su WhatsApp.
      setMode('verify-phone')
      setCode('')
      setPhoneSent(result.phone ?? null)
      if (result.whatsapp_sent) {
        setNotice('Ti abbiamo mandato un codice su WhatsApp.')
      } else if (!result.phone) {
        // Nessun numero a cui mandarlo: il blocco per correggerlo è già
        // aperto qui sotto, ed è l'unica strada.
        setNotice('')
        setError('Il tuo indirizzo è confermato. Scrivi qui sotto il numero a cui mandarti il codice su WhatsApp.')
      } else {
        setNotice('')
        setError(
          'Il tuo indirizzo è confermato, ma non siamo riusciti a mandare il codice su ' +
          'WhatsApp. Controlla il numero qui sotto, riprova con "Invia un nuovo codice" ' +
          'oppure contatta il salone.'
        )
      }
    } catch (err) {
      setError(testoErrore(err, 'Codice non valido'))
    } finally {
      setLoading(false)
    }
  }

  const handleResend = async () => {
    setError('')
    setLoading(true)
    try {
      const result = await resendVerificationCode(email)
      setCode('')
      if (result.email_sent) {
        setNotice('Ti abbiamo inviato un nuovo codice.')
      } else {
        setNotice('')
        setError(
          'Non siamo riusciti a inviare il codice. Riprova fra poco o contatta il salone.'
        )
      }
    } catch {
      setError('Non siamo riusciti a inviare il codice. Riprova fra poco.')
    } finally {
      setLoading(false)
    }
  }

  // Aggiorna sessione e destinazione — l'unico punto in cui la registrazione
  // è davvero finita, che sia dopo uno o due codici a seconda dell'account.
  const finishSignIn = (accessToken: string, refreshToken: string) => {
    clientLogin(accessToken, email, refreshToken)
    navigate(next || '/booking', { state: { justRegistered: true } })
  }

  const handleVerifyPhone = async (e: React.FormEvent) => {
    e.preventDefault()
    setError('')
    setLoading(true)
    try {
      const tokens = await verifyPhone(email, code.trim())
      finishSignIn(tokens.access_token, tokens.refresh_token)
    } catch (err) {
      setError(testoErrore(err, 'Codice non valido'))
    } finally {
      setLoading(false)
    }
  }

  const handleResendPhone = async () => {
    setError('')
    setLoading(true)
    try {
      const result = await resendPhoneCode(email)
      setCode('')
      if (result.whatsapp_sent) {
        setNotice('Ti abbiamo mandato un nuovo codice su WhatsApp.')
      } else {
        setNotice('')
        setError(
          'Non siamo riusciti a mandare il codice su WhatsApp. Riprova fra poco o contatta il salone.'
        )
      }
    } catch {
      setError('Non siamo riusciti a mandare il codice su WhatsApp. Riprova fra poco.')
    } finally {
      setLoading(false)
    }
  }

  /** «Numero sbagliato? Correggilo». Vero se il numero è cambiato, così il
   *  blocco si richiude solo quando c'è qualcosa da aspettare. */
  const handleChangePhone = async (nuovo: string, passwordScritta: string): Promise<boolean> => {
    setError('')
    setLoading(true)
    try {
      // La password è quella appena scritta per registrarsi o per entrare;
      // il blocco la chiede solo se questa pagina non la conosce più.
      const result = await changePhone(email, password || passwordScritta, nuovo)
      setPhoneSent(result.phone)
      setCode('')
      if (result.whatsapp_sent) {
        setNotice(`Ti abbiamo mandato un nuovo codice su WhatsApp al ${telefonoLeggibile(result.phone)}.`)
      } else {
        setNotice('')
        setError(
          'Non siamo riusciti a mandare il codice a questo numero. Controllalo e riprova, ' +
          'oppure contatta il salone.'
        )
      }
      return true
    } catch (err) {
      const res = (err as { response?: { status?: number; data?: { detail?: unknown } } })?.response
      if (res?.status === 422) {
        setError('Questo numero non sembra valido. Scrivilo come 333 123 4567.')
      } else if (res?.status === 401) {
        setError('La password non è giusta. Torna indietro e accedi di nuovo per correggere il numero.')
      } else {
        const detail = res?.data?.detail
        setError(typeof detail === 'string' ? detail : 'Non siamo riusciti a cambiare il numero. Riprova fra poco.')
      }
      return false
    } finally {
      setLoading(false)
    }
  }

  /** Manda il link di reset. La risposta del server è la stessa che
   *  l'indirizzo abbia un account o no — di proposito, per non dire a
   *  chiunque chi è cliente — quindi anche il messaggio qui è uno solo. */
  const handleForgot = async (e: React.FormEvent) => {
    e.preventDefault()
    setError('')
    setNotice('')
    setLoading(true)
    try {
      await clientForgotPassword(email.trim())
      setNotice(
        `Se ${email.trim()} è l'indirizzo del tuo account, ti abbiamo mandato un link ` +
        'per scegliere una nuova password. Vale 2 ore. Se non la trovi, guarda anche ' +
        'nella cartella Spam.'
      )
    } catch (err) {
      setError(
        statoErrore(err) === 429
          ? 'Hai già chiesto diversi link per questo indirizzo. Riprova fra un\'ora, oppure contatta il salone.'
          : 'Non siamo riusciti a mandare il link. Riprova fra poco o contatta il salone.'
      )
    } finally {
      setLoading(false)
    }
  }

  const switchMode = (m: Mode) => {
    setMode(m)
    setError('')
    setNotice('')
    setConfirmPassword('')
    setPhoneSent(null)
  }

  return (
    <div className="min-h-[100dvh] bg-background flex flex-col lg:flex-row">
      {/* ── The plate ────────────────────────────────────────────────
          A full-height ink panel carrying the mark and what the salon is,
          so the door says whose it is before it asks for anything. On
          phones it condenses to a band; the form must stay above the fold. */}
      <div
        className="bg-chrome text-on-chrome shrink-0 pt-safe-t border-b border-border lg:border-b-0 lg:border-r px-6 py-6 flex items-center gap-4 lg:w-[34rem] lg:px-[3.25rem] lg:py-14 lg:flex-col lg:items-stretch lg:justify-between"
      >
        <Logo height={28} className="text-chrome-ink lg:!h-[5.5rem] lg:!w-[13rem]" />

        <div className="hidden lg:flex flex-col gap-5">
          <span className="w-11 h-px bg-chrome-ink" />
          <p className="font-heading text-[27px] leading-[1.4] text-on-chrome">
            Il registro del salone: appuntamenti, incassi e clienti in un unico
            posto.
          </p>
          <p className="text-sm text-chrome-dim">{INDIRIZZO.visita}</p>
        </div>

        <span className="text-xs text-chrome-dim lg:mt-0 ml-auto lg:ml-0 text-right lg:text-left">
          Assistenza {TELEFONO.visibile}
          <span className="tabular-nums"> · {VERSIONE}</span>
        </span>
      </div>

      {/* ── The form ─────────────────────────────────────────────── */}
      <div className="flex-1 flex items-center justify-center px-5 py-10 lg:px-24 pb-safe-b">
        <div className="w-full max-w-[400px] flex flex-col gap-6">
          <div className="flex flex-col gap-2">
            <h1 className="font-heading text-[34px] leading-tight text-foreground">
              {TITLES[mode].title}
            </h1>
            <p className="note">
              {mode === 'verify-phone' && phoneSent ? (
                <>
                  Abbiamo mandato sei cifre su WhatsApp al{' '}
                  <strong className="text-foreground font-medium whitespace-nowrap tabular-nums">
                    {telefonoLeggibile(phoneSent)}
                  </strong>.
                </>
              ) : TITLES[mode].sub}
            </p>
          </div>

          {mode === 'forgot' ? (
            <ForgotForm
              email={email}
              setEmail={setEmail}
              notice={notice}
              error={error}
              loading={loading}
              onSubmit={handleForgot}
              onBack={() => switchMode('signin')}
            />
          ) : mode === 'verify' || mode === 'verify-phone' ? (
            <VerifyForm
              code={code}
              setCode={setCode}
              notice={notice}
              error={error}
              loading={loading}
              onSubmit={mode === 'verify' ? handleVerify : handleVerifyPhone}
              onResend={mode === 'verify' ? handleResend : handleResendPhone}
              onBack={() => switchMode('signin')}
              viaEmail={mode === 'verify'}
              extra={mode === 'verify-phone' ? (
                <CorreggiNumero
                  // Si riapre da capo a ogni numero nuovo, e parte aperto se
                  // un numero non c'è proprio.
                  key={phoneSent ?? 'nessuno'}
                  apertoSubito={!phoneSent}
                  chiediPassword={!password}
                  loading={loading}
                  onSubmit={handleChangePhone}
                />
              ) : undefined}
            />
          ) : (
            <>
              {/* Two named options rather than a pill switch: the ledger
                  labels its choices and marks the live one with a rule. */}
              <div role="tablist" aria-label="Accedi o registrati" className="flex border-b border-rule">
                {(['signin', 'register'] as Mode[]).map(m => (
                  <button
                    key={m}
                    role="tab"
                    type="button"
                    aria-selected={mode === m}
                    onClick={() => switchMode(m)}
                    className={clsx(
                      'font-heading text-[13px] uppercase tracking-[0.12em] px-4 pb-2.5 -mb-px border-b-2 transition-colors',
                      mode === m
                        ? 'border-primary text-foreground'
                        : 'border-transparent text-ink-3 hover:text-foreground'
                    )}
                  >
                    {m === 'signin' ? 'Accedi' : 'Registrati'}
                  </button>
                ))}
              </div>

              {sessioneScaduta && mode === 'signin' && (
                <p role="status" className="text-[13px] border-l-2 border-primary bg-primary/[0.08] px-3 py-2.5">
                  La sessione è scaduta: accedi di nuovo per continuare
                  {next?.startsWith('/booking/new') ? ' — la prenotazione che stavi facendo è stata salvata.' : '.'}
                </p>
              )}

              <form
                onSubmit={mode === 'signin' ? handleSignIn : handleRegister}
                className="flex flex-col gap-4"
              >
                {mode === 'register' && (
                  <>
                    <div className="grid grid-cols-2 gap-3.5">
                      <div>
                        <label htmlFor="first_name" className="label">Nome</label>
                        <input
                          id="first_name"
                          className="input"
                          required
                          autoComplete="given-name"
                          autoCapitalize="words"
                          value={form.first_name}
                          onChange={e => setForm({ ...form, first_name: e.target.value })}
                        />
                      </div>
                      <div>
                        <label htmlFor="last_name" className="label">Cognome</label>
                        <input
                          id="last_name"
                          className="input"
                          required
                          autoComplete="family-name"
                          autoCapitalize="words"
                          value={form.last_name}
                          onChange={e => setForm({ ...form, last_name: e.target.value })}
                        />
                      </div>
                    </div>
                    <div>
                      <label htmlFor="phone" className="label">Telefono</label>
                      <input
                        id="phone"
                        className="input"
                        type="tel"
                        inputMode="tel"
                        autoComplete="tel"
                        placeholder="333 1234567"
                        required
                        value={form.phone}
                        onChange={e => setForm({ ...form, phone: e.target.value })}
                      />
                    </div>
                    <div>
                      <label htmlFor="birth_date" className="label">Data di nascita</label>
                      <input
                        id="birth_date"
                        className="input"
                        type="date"
                        autoComplete="bday"
                        required
                        min={PRIMA_DATA}
                        max={TODAY}
                        value={form.birth_date}
                        onChange={e => setForm({ ...form, birth_date: e.target.value })}
                      />
                    </div>
                  </>
                )}

                <div>
                  <label htmlFor="email" className="label">Email</label>
                  <input
                    id="email"
                    type="email"
                    inputMode="email"
                    autoComplete={mode === 'signin' ? 'username' : 'email'}
                    autoCapitalize="none"
                    className="input"
                    value={email}
                    onChange={e => setEmail(e.target.value)}
                    placeholder="nome@esempio.it"
                    required
                  />
                </div>

                <div>
                  <label htmlFor="password" className="label">Password</label>
                  <div className="relative">
                    <input
                      id="password"
                      type={showPassword ? 'text' : 'password'}
                      autoComplete={mode === 'signin' ? 'current-password' : 'new-password'}
                      className="input pr-12"
                      value={password}
                      onChange={e => setPassword(e.target.value)}
                      placeholder="••••••••"
                      minLength={mode === 'register' ? MIN_PASSWORD : undefined}
                      required
                    />
                    <button
                      type="button"
                      onClick={() => setShowPassword(s => !s)}
                      className="absolute right-0.5 top-1/2 -translate-y-1/2 btn-icon !w-10 !h-10"
                      aria-label={showPassword ? 'Nascondi password' : 'Mostra password'}
                    >
                      {showPassword ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
                    </button>
                  </div>
                  {mode === 'register' && (
                    <p className="text-xs text-ink-3 mt-1.5">Almeno {MIN_PASSWORD} caratteri.</p>
                  )}
                  {mode === 'signin' && (
                    <button
                      type="button"
                      onClick={() => switchMode('forgot')}
                      className="mt-1.5 text-[13px] text-primary-dark hover:underline"
                    >
                      Password dimenticata?
                    </button>
                  )}
                </div>

                {mode === 'register' && (
                  <div>
                    <label htmlFor="confirm_password" className="label">Ripeti password</label>
                    <input
                      id="confirm_password"
                      // Same visibility toggle as the field above, so someone who
                      // chose to see what they are typing sees both.
                      type={showPassword ? 'text' : 'password'}
                      autoComplete="new-password"
                      className="input"
                      value={confirmPassword}
                      onChange={e => setConfirmPassword(e.target.value)}
                      placeholder="••••••••"
                      required
                    />
                    {/* Said as soon as it is knowable rather than on submit: a typo
                        is easiest to fix while the keyboard is still open. */}
                    {confirmPassword && password !== confirmPassword && (
                      <p className="text-xs text-danger mt-1.5">
                        Le due password non coincidono.
                      </p>
                    )}
                    {confirmPassword && password === confirmPassword && (
                      <p className="text-xs text-primary-dark mt-1.5">
                        Le password coincidono.
                      </p>
                    )}
                  </div>
                )}

                {/* Placed once, above the button, rather than as a hint under each
                    contact field: it explains what both of them are collected for. */}
                {mode === 'register' && (
                  <p className="text-xs text-ink-3">
                    Riceverai le comunicazioni sui tuoi appuntamenti via email e
                    WhatsApp. Se un'email non arriva, controlla anche la cartella
                    Spam.
                  </p>
                )}

                <ErrorNote error={error} />

                <button
                  type="submit"
                  disabled={loading || (mode === 'register' && password !== confirmPassword)}
                  className="btn-primary w-full mt-1"
                >
                  {loading ? (
                    <>
                      <Loader2 className="w-4 h-4 animate-spin" />
                      {mode === 'signin' ? 'Accesso in corso…' : 'Registrazione…'}
                    </>
                  ) : mode === 'signin' ? (
                    'Entra'
                  ) : (
                    'Crea account'
                  )}
                </button>
              </form>

              <p className="text-[13px] text-ink-3 border-t border-rule pt-4">
                {mode === 'signin' ? (
                  <>
                    Non hai un account?{' '}
                    <button
                      type="button"
                      onClick={() => switchMode('register')}
                      className="text-primary-dark hover:underline"
                    >
                      Registrati
                    </button>{' '}
                    per prenotare online.
                  </>
                ) : (
                  <>Lavori nel salone? Il tuo accesso lo crea l'amministratore.</>
                )}
              </p>
            </>
          )}
        </div>
      </div>
    </div>
  )
}

/* ── Password dimenticata ────────────────────────────────────────── */

/**
 * Chiede il link di reset. Dopo l'invio il modulo resta lì, con l'indirizzo
 * ancora scritto: chi si accorge di averlo sbagliato lo corregge e rimanda.
 *
 * Solo per le clienti: gli accessi dello staff li reimposta l'amministratore
 * da «Team e accessi», e il server per un indirizzo dello staff non manda
 * niente — lo si dice, altrimenti un collaboratore aspetta una mail che non
 * arriverà.
 */
function ForgotForm({ email, setEmail, notice, error, loading, onSubmit, onBack }: {
  email: string
  setEmail: (v: string) => void
  notice: string
  error: string
  loading: boolean
  onSubmit: (e: React.FormEvent) => void
  onBack: () => void
}) {
  return (
    <>
      <form onSubmit={onSubmit} className="flex flex-col gap-4">
        <div>
          <label htmlFor="forgot_email" className="label">Email</label>
          <input
            id="forgot_email"
            type="email"
            inputMode="email"
            autoComplete="email"
            autoCapitalize="none"
            className="input"
            value={email}
            onChange={e => setEmail(e.target.value)}
            placeholder="nome@esempio.it"
            autoFocus
            required
          />
        </div>

        {notice && (
          <p role="status" className="text-[13px] border-l-2 border-primary bg-primary/[0.08] px-3 py-2.5">
            {notice}
          </p>
        )}
        <ErrorNote error={error} />

        <button type="submit" disabled={loading} className="btn-primary w-full mt-1">
          {loading ? (
            <><Loader2 className="w-4 h-4 animate-spin" /> Invio in corso…</>
          ) : notice ? 'Manda di nuovo' : 'Mandami il link'}
        </button>
      </form>

      <div className="flex flex-col gap-3 border-t border-rule pt-4">
        <p className="text-[13px] text-ink-3">
          Lavori nel salone? La tua password la reimposta l'amministratore.
        </p>
        <button
          type="button"
          onClick={onBack}
          className="self-start text-[13px] text-ink-3 hover:text-foreground"
        >
          Torna all'accesso
        </button>
      </div>
    </>
  )
}

/* ── Error note ──────────────────────────────────────────────────── */

function ErrorNote({ error }: { error: string }) {
  if (!error) return null
  return (
    <p
      role="alert"
      className="flex items-start gap-2 text-[13px] text-danger border-l-2 border-danger bg-danger/[0.08] px-3 py-2.5"
    >
      <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" />
      {error}
    </p>
  )
}

interface VerifyProps {
  code: string
  setCode: (v: string) => void
  notice: string
  error: string
  loading: boolean
  onSubmit: (e: React.FormEvent) => void
  onResend: () => void
  onBack: () => void
  /** Il codice arriva per email: allora si ricorda di guardare lo spam. */
  viaEmail?: boolean
  /** Sotto il modulo e fuori da esso (un form non ne può contenere un altro). */
  extra?: React.ReactNode
}

/**
 * The step between creating an account and having one.
 *
 * Kept deliberately bare: at this point the person is holding a phone in one
 * hand and their inbox in the other, and anything beyond the code is in the way.
 */
function VerifyForm({
  code, setCode, notice, error, loading, onSubmit, onResend, onBack, viaEmail = false, extra,
}: VerifyProps) {
  return (
    <>
      <form onSubmit={onSubmit} className="flex flex-col gap-4">
        {/* Only what the caller set: when a send failed there is an error to
            show instead, and claiming a code is on its way would contradict it. */}
        {notice && <p className="text-[13px] text-muted-foreground">{notice}</p>}

        <div>
          <label htmlFor="code" className="label">Codice di verifica</label>
          <input
            id="code"
            className="input text-center font-heading text-3xl tracking-[0.4em] tabular-nums py-3"
            // A numeric keypad on phones, and the OS offer to fill the code
            // straight from the notification.
            inputMode="numeric"
            autoComplete="one-time-code"
            pattern="[0-9]*"
            maxLength={6}
            autoFocus
            required
            placeholder="000000"
            value={code}
            onChange={e => setCode(e.target.value.replace(/\D/g, '').slice(0, 6))}
          />
          <p className="text-xs text-ink-3 mt-1.5">Sei cifre, valido per 15 minuti.</p>
          {/* Le email del salone a volte finiscono nello spam, soprattutto la
              prima volta: chi non vede il codice pensa che non sia partito. */}
          {viaEmail && (
            <p className="text-xs text-ink-3 mt-1">
              Se non la trovi, guarda anche nella cartella Spam o Posta indesiderata e segnala il messaggio come «non spam»: le prossime arriveranno nella posta in arrivo.
            </p>
          )}
        </div>

        <ErrorNote error={error} />

        <button
          type="submit"
          disabled={loading || code.length < 6}
          className="btn-primary w-full mt-1"
        >
          {loading ? (
            <><Loader2 className="w-4 h-4 animate-spin" /> Verifica in corso…</>
          ) : (
            'Conferma'
          )}
        </button>
      </form>

      {extra}

      <div className="flex items-center justify-between gap-3 border-t border-rule pt-4">
        <button
          type="button"
          onClick={onResend}
          disabled={loading}
          className="text-[13px] text-primary-dark hover:underline disabled:opacity-50"
        >
          Invia un nuovo codice
        </button>
        <button
          type="button"
          onClick={onBack}
          className="text-[13px] text-ink-3 hover:text-foreground"
        >
          Torna indietro
        </button>
      </div>
    </>
  )
}

/**
 * «Numero sbagliato? Correggilo», sotto il codice WhatsApp.
 *
 * Chiuso è una riga sola: quasi tutti il numero l'hanno scritto giusto, e a
 * questo punto hanno il telefono in una mano. Il numero nuovo riceve un
 * codice suo; quello di prima resta sulla scheda finché il codice non torna.
 */
function CorreggiNumero({ apertoSubito, chiediPassword, loading, onSubmit }: {
  apertoSubito: boolean
  chiediPassword: boolean
  loading: boolean
  onSubmit: (numero: string, password: string) => Promise<boolean>
}) {
  const [aperto, setAperto] = useState(apertoSubito)
  const [numero, setNumero] = useState('')
  const [pwd, setPwd] = useState('')

  if (!aperto) {
    return (
      <button
        type="button"
        onClick={() => setAperto(true)}
        className="self-start text-[13px] text-primary-dark hover:underline"
      >
        Numero sbagliato? Correggilo
      </button>
    )
  }

  return (
    <form
      onSubmit={async e => {
        e.preventDefault()
        if (await onSubmit(numero, pwd)) {
          setAperto(false)
          setNumero('')
          setPwd('')
        }
      }}
      className="flex flex-col gap-3 border-l-2 border-primary pl-3.5"
    >
      <div>
        <label htmlFor="nuovo_numero" className="label">Il tuo numero di cellulare</label>
        <input
          id="nuovo_numero"
          className="input"
          type="tel"
          inputMode="tel"
          autoComplete="tel"
          required
          placeholder="333 123 4567"
          value={numero}
          onChange={e => setNumero(e.target.value)}
        />
        <p className="text-xs text-ink-3 mt-1.5">
          Il codice nuovo arriva su WhatsApp a questo numero.
        </p>
      </div>
      {chiediPassword && (
        <div>
          <label htmlFor="password_numero" className="label">La tua password</label>
          <input
            id="password_numero"
            className="input"
            type="password"
            autoComplete="current-password"
            required
            value={pwd}
            onChange={e => setPwd(e.target.value)}
          />
        </div>
      )}
      <div className="flex items-center gap-3">
        <button
          type="submit"
          disabled={loading || numero.replace(/\D/g, '').length < 6}
          className="btn-primary btn-sm"
        >
          Manda il codice
        </button>
        {!apertoSubito && (
          <button type="button" onClick={() => setAperto(false)} className="btn-secondary btn-sm">
            Annulla
          </button>
        )}
      </div>
    </form>
  )
}
