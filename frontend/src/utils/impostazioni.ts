import type { BookingConfig, ChiusuraSalone } from '@/types'

/** I campi della pagina Impostazioni; i messaggi vuoti sono `''`, non null. */
export interface Impostazioni {
  is_enabled: boolean
  min_advance_hours: number
  max_advance_days: number
  min_cancel_hours: number
  closed_weekdays: number[]
  closed_dates: ChiusuraSalone[]
  whatsapp_enabled: boolean
  whatsapp_reminder_hours: number
  whatsapp_booking_message: string
  whatsapp_reminder_message: string
}

export const impostazioniDa = (c: BookingConfig): Impostazioni => ({
  is_enabled: c.is_enabled,
  min_advance_hours: c.min_advance_hours,
  max_advance_days: c.max_advance_days,
  min_cancel_hours: c.min_cancel_hours,
  closed_weekdays: c.closed_weekdays ?? [0, 1],
  closed_dates: c.closed_dates ?? [],
  whatsapp_enabled: c.whatsapp_enabled,
  whatsapp_reminder_hours: c.whatsapp_reminder_hours,
  whatsapp_booking_message: c.whatsapp_booking_message ?? '',
  whatsapp_reminder_message: c.whatsapp_reminder_message ?? '',
})

// L'ordine in cui si toccano i giorni non è una modifica.
const confrontabile = (v: unknown) =>
  JSON.stringify(Array.isArray(v) ? v.map(x => JSON.stringify(x)).sort() : v)

/** I soli campi diversi, come li vuole il server: un messaggio svuotato è
    `null`, cioè «torna a quello predefinito». */
export function soloCambiati(prima: Impostazioni, dopo: Impostazioni): Partial<BookingConfig> {
  return Object.fromEntries(
    (Object.keys(dopo) as (keyof Impostazioni)[])
      .filter(k => confrontabile(prima[k]) !== confrontabile(dopo[k]))
      .map(k => [k, dopo[k] === '' ? null : dopo[k]]),
  )
}
