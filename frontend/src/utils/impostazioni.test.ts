import { describe, expect, it } from 'vitest'
import type { BookingConfig } from '@/types'
import { impostazioniDa, soloCambiati } from './impostazioni'

const config = {
  is_enabled: true, min_advance_hours: 2, max_advance_days: 60, min_cancel_hours: 24,
  closed_weekdays: [0, 1], closed_dates: [{ dal: '2026-12-24', al: '2026-12-27', nota: 'Natale' }],
  whatsapp_enabled: true, whatsapp_reminder_hours: 24,
  whatsapp_booking_message: 'Ciao {nome}', whatsapp_reminder_message: null,
} as unknown as BookingConfig

const prima = impostazioniDa(config)

describe('soloCambiati', () => {
  it('senza modifiche non manda niente', () => {
    expect(soloCambiati(prima, { ...prima })).toEqual({})
  })

  it('manda il campo toccato e non le chiusure né WhatsApp', () => {
    expect(soloCambiati(prima, { ...prima, min_advance_hours: 4 })).toEqual({ min_advance_hours: 4 })
  })

  it('un messaggio svuotato torna a quello predefinito', () => {
    expect(soloCambiati(prima, { ...prima, whatsapp_booking_message: '' }))
      .toEqual({ whatsapp_booking_message: null })
  })

  it('togliere e rimettere un giorno non è una modifica', () => {
    expect(soloCambiati(prima, { ...prima, closed_weekdays: [1, 0] })).toEqual({})
  })
})
