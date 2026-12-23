import { parseISO as leggi } from 'date-fns'
import { TZDate, tz } from '@date-fns/tz'

/**
 * Gli orari sono sempre quelli del salone, dovunque sia chi guarda.
 *
 * Con le date normali di JavaScript una cliente a Londra leggeva «09:00» per
 * un posto delle 10:00, e un computer col fuso sbagliato salvava appuntamenti
 * spostati. Una data nata da qui porta il fuso con sé: `getHours()`,
 * `setHours()` e le funzioni di date-fns lavorano sull'ora di Roma.
 *
 * `new Date(x)` di una di queste la riporta al fuso del dispositivo: per
 * copiarla si usa `toDate` di date-fns.
 */
export const FUSO = 'Europe/Rome'

export const adesso = (): Date => TZDate.tz(FUSO)

/** Un istante del server, o un orario senza fuso inteso come ora del salone. */
export const parseISO = (testo: string): Date => leggi(testo, { in: tz(FUSO) })

/** Un istante in millisecondi, all'ora del salone. */
export const daMillisecondi = (ms: number): Date => new TZDate(ms, FUSO)
