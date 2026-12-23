import { format } from 'date-fns'
import { it } from 'date-fns/locale'
import novita from '@/config/novita.json'
import { VERSIONE } from '@/config/version'
import { parseISO } from '@/utils/ora'
import { PageHeader } from '@/components/ui'

/**
 * Cosa è cambiato nel gestionale, detto a chi lo usa.
 *
 * Il CHANGELOG lo scrive lo script dai commit e parla a chi programma; queste
 * voci si scrivono a mano in `config/novita.json`, sotto «prossima», e al
 * rilascio `scripts/release.py` ci mette il numero e la data.
 */
export default function NovitaPage() {
  return (
    <div className="space-y-5 max-w-2xl">
      <PageHeader title="Novità" subtitle={`Stai usando la versione ${VERSIONE}`} />
      {novita.map(n => (
        <section key={n.versione} className="panel">
          <div className="band px-5 py-3 flex items-baseline justify-between gap-3">
            <h2 className="font-heading text-[17px] tracking-[0.03em] text-foreground first-letter:uppercase">
              {n.data ? format(parseISO(n.data), 'd MMMM yyyy', { locale: it }) : 'In arrivo'}
            </h2>
            {n.data && <span className="text-[12px] text-ink-3 tabular-nums">{n.versione}</span>}
          </div>
          <ul className="px-5 py-4 space-y-2.5 list-disc list-outside ml-4 marker:text-primary">
            {n.voci.map(v => (
              <li key={v} className="text-sm leading-relaxed text-foreground pl-1">{v}</li>
            ))}
          </ul>
        </section>
      ))}
    </div>
  )
}
