import { isPast } from 'date-fns'
import type { Appointment } from '@/types'
import { parseISO } from '@/utils/ora'

/**
 * Cosa succede alla cliente se il salone rifiuta, annulla o sposta: le arriva
 * un'email, un WhatsApp o tutti e due, oppure va chiamata. Le stesse regole del server
 * (`notify_client_change`): niente per un appuntamento già passato.
 */
export default function AvvisoCliente({ appuntamento: a, sposta = false }: {
  appuntamento: Appointment
  sposta?: boolean
}) {
  if (isPast(parseISO(a.start_time))) return null
  // Una richiesta spostata riceve la conferma quando la si accetta.
  if (sposta && a.status !== 'confirmed') return null
  const email = a.client_has_email
  const whatsapp = a.client_gets_whatsapp
  const cosa = email && whatsapp ? 'arrivano un’email e un WhatsApp' : email ? 'arriva un’email' : 'arriva un WhatsApp'
  // Il motivo sta solo nell'email: su WhatsApp il testo è quello approvato da Meta.
  const motivo = !email
    ? ' Il motivo che scrivi non le arriva.'
    : whatsapp ? ' Il motivo, se lo scrivi, è nell’email.' : ''
  return (
    <p className="text-[13px] text-muted-foreground">
      {email || whatsapp
        ? sposta
          ? `Alla cliente ${cosa} col nuovo orario fra qualche minuto.`
          : `Alla cliente ${cosa}${email && !whatsapp ? ', col motivo se lo scrivi' : ''}.${motivo}`
        : <>La cliente non ha lasciato l’email: conviene chiamarla{a.client_phone && <>
            {' '}al <a href={`tel:${a.client_phone.replace(/\s/g, '')}`} className="text-primary-dark underline tabular-nums whitespace-nowrap">{a.client_phone}</a>
          </>}.</>}
    </p>
  )
}
