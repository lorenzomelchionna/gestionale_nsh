import { isPast } from 'date-fns'
import { AlertTriangle } from 'lucide-react'
import type { Appointment } from '@/types'
import { parseISO } from '@/utils/ora'

const COSA: Record<string, string> = {
  conferma: 'La conferma non è arrivata',
  promemoria: 'Il promemoria non è arrivato',
  rifiuto: 'L’avviso di richiesta non accettata non è arrivato',
  annullamento: 'L’avviso di annullamento non è arrivato',
  spostamento: 'L’avviso di spostamento non è arrivato',
}

/** L'ultimo avviso non è arrivato da nessuna parte, e c'è ancora tempo per chiamare. */
const daChiamare = (a: Appointment) => !!a.avviso_non_arrivato && !isPast(parseISO(a.start_time))

/** Il segno accanto al nome, dove c'è posto solo per quello. */
export function SegnoNonArrivato({ appuntamento: a }: { appuntamento: Appointment }) {
  if (!daChiamare(a)) return null
  return <AlertTriangle className="inline w-3.5 h-3.5 mr-1 -mt-0.5" role="img" aria-label="Avviso non arrivato" />
}

export default function AvvisoNonArrivato({ appuntamento: a }: { appuntamento: Appointment }) {
  if (!daChiamare(a)) return null
  return (
    <p role="alert" className="text-[13px] text-danger border-l-2 border-danger bg-danger/[0.08] px-3 py-2.5 mb-2">
      {COSA[a.avviso_non_arrivato!] ?? 'L’ultimo avviso non è arrivato'} alla cliente: conviene chiamarla
      {a.client_phone && <>
        {' '}al <a href={`tel:${a.client_phone.replace(/\s/g, '')}`} className="underline tabular-nums whitespace-nowrap">{a.client_phone}</a>
      </>}.
    </p>
  )
}
