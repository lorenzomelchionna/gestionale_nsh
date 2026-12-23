// @vitest-environment node
import { addMinutes, format, isSameDay, isToday, startOfDay, toDate } from 'date-fns'
import { describe, expect, it } from 'vitest'
import { adesso, parseISO } from './ora'

// Il file di configurazione dei tipi non ha Node, e serve solo qui.
const ambiente = (globalThis as unknown as { process: { env: Record<string, string> } }).process.env
ambiente.TZ = 'America/New_York'

describe('ora del salone, su un dispositivo a New York', () => {
  it('il dispositivo è davvero altrove', () => {
    expect(new Date('2026-12-23T09:00:00Z').getHours()).toBe(4)
  })
  it('mostra gli istanti del server all\'ora di Roma, d\'inverno e d\'estate', () => {
    expect(format(parseISO('2026-12-23T09:00:00Z'), 'HH:mm')).toBe('10:00')
    expect(format(parseISO('2026-07-23T08:00:00+00:00'), 'HH:mm')).toBe('10:00')
  })
  it('un orario scritto senza fuso è quello del salone', () => {
    expect(parseISO('2026-12-23T10:00').getTime()).toBe(Date.parse('2026-12-23T09:00:00Z'))
    expect(new Date(parseISO('2026-12-23T10:00').toISOString()).getTime()).toBe(Date.parse('2026-12-23T09:00:00Z'))
  })
  it('regge copie, somme, inizio giorno e confronti', () => {
    const d = toDate(parseISO('2026-12-23T23:30:00Z')) // 00:30 del 24 a Roma
    expect(format(d, 'dd HH:mm')).toBe('24 00:30')
    d.setHours(9, 0, 0, 0)
    expect(d.getTime()).toBe(Date.parse('2026-12-24T08:00:00Z'))
    expect(format(addMinutes(d, 30), 'HH:mm')).toBe('09:30')
    expect(startOfDay(d).getTime()).toBe(Date.parse('2026-12-23T23:00:00Z'))
    expect(isSameDay(parseISO('2026-12-23T23:30:00Z'), d)).toBe(true)
    expect(isToday(adesso())).toBe(true)
  })
})
