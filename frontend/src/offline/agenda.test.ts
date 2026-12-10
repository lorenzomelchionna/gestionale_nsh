import { describe, expect, it, vi } from 'vitest'

// `agenda.ts` importa il client dell'API, che all'import legge i token da
// `localStorage`: qui non c'è un browser, e la funzione provata non chiama
// il server.
vi.mock('@/services/api', () => ({
  getAbsencesInRange: vi.fn(), getAppointmentsInRange: vi.fn(), getChiusure: vi.fn(),
  getCollaborators: vi.fn(), getExtraDaysInRange: vi.fn(),
}))

import { chiusureDaCopia, type Copia } from './agenda'
import type { BookingConfig } from '@/types'

const base: Copia = {
  versione: 1,
  salvataAlle: '2026-12-07T10:00:00.000Z',
  dal: '2026-12-06',
  al: '2026-12-21',
  appuntamenti: [],
}

const natale = { dal: '2026-12-24', al: '2026-12-27', nota: 'Natale' }

describe('chiusureDaCopia', () => {
  it('senza copia non inventa niente', () => {
    expect(chiusureDaCopia(null)).toBeUndefined()
  })

  it('copia nuova: usa le chiusure salvate', () => {
    const chiusure = { closed_weekdays: [0], closed_dates: [natale] }
    expect(chiusureDaCopia({ ...base, chiusure })).toEqual(chiusure)
  })

  it('copia nuova: le chiusure vincono sulla configurazione vecchia', () => {
    const chiusure = { closed_weekdays: [0], closed_dates: [] }
    const configurazione = { closed_weekdays: [0, 1], closed_dates: [natale] } as unknown as BookingConfig
    expect(chiusureDaCopia({ ...base, chiusure, configurazione })).toEqual(chiusure)
  })

  it("copia vecchia di un admin: le legge dalla configurazione intera", () => {
    const configurazione = {
      id: 1, closed_weekdays: [0, 1], closed_dates: [natale], whatsapp_booking_message: 'x',
    } as unknown as BookingConfig
    expect(chiusureDaCopia({ ...base, configurazione })).toEqual({
      closed_weekdays: [0, 1], closed_dates: [natale],
    })
  })

  it('copia vecchia senza date di chiusura: elenco vuoto, non undefined', () => {
    const configurazione = { closed_weekdays: [0, 1] } as unknown as BookingConfig
    expect(chiusureDaCopia({ ...base, configurazione })?.closed_dates).toEqual([])
  })

  it('copia vecchia di un collaboratore, senza nessuna delle due: undefined', () => {
    // Il calendario allora ripiega sui default, e la chiamata vera resta l'errore.
    expect(chiusureDaCopia(base)).toBeUndefined()
  })
})
