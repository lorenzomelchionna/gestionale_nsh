import { isPast, parseISO } from 'date-fns'
import type { Appointment } from '@/types'

/**
 * Cosa succede alla cliente se il salone rifiuta, annulla o sposta: le arriva
 * un'email, oppure va chiamata. Le stesse regole del server
 * (`notify_client_change`): niente per un appuntamento già passato.
 */
export default function AvvisoCliente({ appuntamento: a, sposta = false }: {
  appuntamento: Appointment
  sposta?: boolean
}) {
  if (isPast(parseISO(a.start_time))) return null
  // Una richiesta spostata riceve la conferma quando la si accetta.
  if (sposta && a.status !== 'confirmed') return null
  return (
    <p className="text-[13px] text-muted-foreground">
      {a.client_has_email
        ? sposta
          ? 'Alla cliente arriva un’email col nuovo orario fra qualche minuto.'
          : 'Alla cliente arriva un’email, col motivo se lo scrivi.'
        : <>La cliente non ha lasciato l’email: conviene chiamarla{a.client_phone && <>
            {' '}al <a href={`tel:${a.client_phone.replace(/\s/g, '')}`} className="text-primary-dark underline tabular-nums whitespace-nowrap">{a.client_phone}</a>
          </>}.</>}
    </p>
  )
}
