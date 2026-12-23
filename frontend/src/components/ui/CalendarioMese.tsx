import { useState } from 'react'
import { addDays, addMonths, format, getDaysInMonth, isSameDay, startOfMonth, subMonths } from 'date-fns'
import { it } from 'date-fns/locale'
import { ChevronLeft, ChevronRight } from 'lucide-react'
import clsx from 'clsx'
import { adesso } from '@/utils/ora'

const GIORNI = ['Lu', 'Ma', 'Me', 'Gi', 'Ve', 'Sa', 'Do']

/**
 * Un mese da sfogliare, per scegliere un giorno: il calendario del nuovo
 * appuntamento e il salto a una data nell'agenda.
 *
 * `disabilitato` toglie il giorno dalla scelta (barrato), `chiuso` lo segna
 * soltanto: nell'agenda un giorno di chiusura si deve poter aprire lo stesso,
 * per vedere cosa c'era.
 */
export default function CalendarioMese({ scelto, onScegli, disabilitato, chiuso }: {
  scelto: Date
  onScegli: (d: Date) => void
  disabilitato?: (d: Date) => boolean
  chiuso?: (d: Date) => boolean
}) {
  const [mese, setMese] = useState(() => startOfMonth(scelto))
  const primo = startOfMonth(mese)
  // Lunedì = 0 … domenica = 6
  const vuoti = (primo.getDay() + 6) % 7
  const giorni: (Date | null)[] = [
    ...Array<null>(vuoti).fill(null),
    ...Array.from({ length: getDaysInMonth(mese) }, (_, i) => addDays(primo, i)),
  ]
  const oggi = adesso()

  return (
    <div className="border border-border overflow-hidden bg-surface">
      <div className="flex items-center justify-between px-3 py-2 bg-band border-b border-border">
        <button type="button" onClick={() => setMese(m => subMonths(m, 1))} aria-label="Mese precedente" className="p-1 hover:bg-foreground/[0.05] rounded">
          <ChevronLeft className="w-4 h-4" />
        </button>
        <span className="text-sm font-medium first-letter:uppercase" aria-live="polite">
          {format(mese, 'MMMM yyyy', { locale: it })}
        </span>
        <button type="button" onClick={() => setMese(m => addMonths(m, 1))} aria-label="Mese successivo" className="p-1 hover:bg-foreground/[0.05] rounded">
          <ChevronRight className="w-4 h-4" />
        </button>
      </div>
      <div className="grid grid-cols-7 text-center text-xs text-muted-foreground py-1 border-b border-border">
        {GIORNI.map(g => <span key={g}>{g}</span>)}
      </div>
      <div className="grid grid-cols-7 gap-y-0.5 p-1">
        {giorni.map((d, i) => {
          if (!d) return <span key={i} />
          const off = disabilitato?.(d) ?? false
          const segnato = !off && (chiuso?.(d) ?? false)
          const sel = isSameDay(d, scelto)
          const isOggi = isSameDay(d, oggi)
          return (
            <button
              key={i}
              type="button"
              disabled={off}
              onClick={() => onScegli(d)}
              aria-label={format(d, 'EEEE d MMMM yyyy', { locale: it }) + (off || segnato ? ', salone chiuso' : '')}
              aria-pressed={sel}
              className={clsx(
                'h-8 w-full rounded text-sm tabular-nums transition-colors',
                off && 'text-danger line-through cursor-not-allowed opacity-60',
                !off && sel && 'bg-primary text-white font-semibold',
                !off && !sel && isOggi && 'border border-primary text-primary',
                !off && !sel && !isOggi && 'hover:bg-foreground/[0.05]',
                segnato && !sel && 'text-muted-foreground/60',
              )}
            >
              {d.getDate()}
            </button>
          )
        })}
      </div>
    </div>
  )
}
