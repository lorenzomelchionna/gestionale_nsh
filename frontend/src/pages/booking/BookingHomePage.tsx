import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { useClientAuth } from '@/components/layout/BookingLayout'
import { publicGetServices } from '@/services/publicApi'
import { MessageCircle } from 'lucide-react'
import { WHATSAPP } from '@/config/business'

/** Half an hour to a slot — the same unit the booking flow converts with, so
    the price list and the summary quote the same duration. */
const MINUTES_PER_SLOT = 30

const COSA_PUOI_FARE = [
  {
    titolo: 'Prenotare quando vuoi',
    testo: 'Vedi gli orari liberi di ognuno di noi e scegli il tuo, anche a salone chiuso.',
  },
  {
    titolo: 'Non dimenticare l’appuntamento',
    testo: 'Conferma e promemoria ti arrivano da soli.',
  },
  {
    titolo: 'Gestire i tuoi appuntamenti',
    testo: 'Con un account li ritrovi tutti: puoi chiedere un altro orario o annullare senza telefonare.',
  },
  {
    titolo: 'Metterti in lista d’attesa',
    testo: 'Non c’è l’orario che cerchi? Con un account ti segni, e se si libera un posto ti avvisiamo.',
  },
]

export default function BookingHomePage() {
  const { token } = useClientAuth()

  const { data: services } = useQuery({
    queryKey: ['public-services'],
    queryFn: publicGetServices,
  })

  const listino = (services ?? []).filter(s => s.bookable_online)

  return (
    <div className="flex flex-col gap-10 py-2">
      {/* The salon says who it is before it asks for anything: the trade, the
          year, then the invitation. */}
      <section className="flex flex-col gap-4">
        <span className="kicker">Special haircut salon · dal 2016</span>
        <h1 className="font-heading text-[clamp(2.25rem,1.6rem+3vw,3.5rem)] leading-[1.06] text-foreground max-w-[28rem]">
          Prenota il tuo posto in poltrona
        </h1>
        <p className="text-base leading-relaxed text-muted-foreground max-w-[26rem]">
          Scegli il servizio, la persona e l'orario. Ti confermiamo noi, di
          solito entro un'ora.
        </p>

        {/* Primary action sits high on the page so it is reachable without
            scrolling on a phone. */}
        <div className="flex flex-col sm:flex-row gap-2.5 mt-2">
          <Link to="/booking/new" className="btn-primary sm:px-8">
            Prenota ora
          </Link>
          <Link
            to={token ? '/booking/account' : '/login'}
            className="btn-secondary sm:px-7"
          >
            {token ? 'I miei appuntamenti' : 'Area personale'}
          </Link>
        </div>

        {/* La chat senza salvare il numero: chi lo salvava male si sentiva dire
            da WhatsApp che il salone non c'è. */}
        <a
          href={WHATSAPP}
          target="_blank"
          rel="noopener noreferrer"
          className="inline-flex items-center gap-2 self-start text-sm text-primary-dark underline underline-offset-4 hover:text-foreground"
        >
          <MessageCircle className="w-4 h-4" aria-hidden="true" />
          Scrivici su WhatsApp
        </a>

        {/* Said up front, so nobody stops at "Area personale" thinking an
            account comes first. */}
        {!token && (
          <p className="note">
            Puoi prenotare anche senza account: bastano nome, cognome e un codice
            che ti mandiamo su WhatsApp.
          </p>
        )}
      </section>

      {/* Il QR sul bancone porta qui: chi arriva la prima volta deve capire
          cosa ci può fare, prima che gli si chieda di registrarsi. A chi è già
          entrato non serve. */}
      {!token && (
        <section className="flex flex-col gap-4" aria-labelledby="cosa-puoi-fare">
          <h2 id="cosa-puoi-fare" className="kicker border-b border-rule pb-2.5">
            Cosa puoi fare da qui
          </h2>
          <ul className="flex flex-col">
            {COSA_PUOI_FARE.map(({ titolo, testo }) => (
              <li key={titolo} className="flex flex-col gap-1 py-3.5 border-b border-rule-soft last:border-b-0">
                <span className="font-heading text-[19px] leading-tight tracking-[0.03em] text-foreground">
                  {titolo}
                </span>
                <span className="text-sm leading-relaxed text-muted-foreground max-w-[34rem]">{testo}</span>
              </li>
            ))}
          </ul>
          <Link to="/login?registrati" className="btn-secondary self-stretch sm:self-start sm:px-7">
            Crea il tuo account
          </Link>
        </section>
      )}

      {/* The price list, set as one: name, what it involves, and what it costs
          closing the line — the way it hangs on the wall. */}
      {listino.length > 0 && (
        <section className="flex flex-col gap-4">
          <span className="kicker border-b border-rule pb-2.5">Listino</span>
          <div className="flex flex-col">
            {listino.map(s => (
              <div
                key={s.id}
                className="flex items-baseline gap-4 py-3.5 border-b border-rule-soft last:border-b-0"
              >
                <div className="flex-1 min-w-0 flex flex-col gap-1">
                  <span className="font-heading text-[19px] leading-tight tracking-[0.03em] text-foreground">
                    {s.name}
                  </span>
                  <span className="text-[13px] text-ink-3">
                    {s.description ? `${s.description} · ` : ''}
                    <span className="tabular-nums">
                      {s.duration_slots * MINUTES_PER_SLOT} min
                    </span>
                  </span>
                </div>
                <span className="text-[17px] tabular-nums text-primary-dark shrink-0">
                  €{s.price.toFixed(2)}
                </span>
              </div>
            ))}
          </div>
        </section>
      )}
    </div>
  )
}
