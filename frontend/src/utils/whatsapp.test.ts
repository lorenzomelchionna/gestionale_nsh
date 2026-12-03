import { describe, expect, it } from 'vitest'
import { linkWhatsApp } from './whatsapp'
import { TELEFONO, WHATSAPP } from '../config/business'

describe('linkWhatsApp', () => {
  it('toglie il + e tiene lo zero del fisso', () => {
    expect(linkWhatsApp('+3908251728148')).toBe('https://wa.me/3908251728148')
  })

  it('il link del sito è quello del fisso del salone', () => {
    expect(WHATSAPP).toBe('https://wa.me/3908251728148')
    expect(WHATSAPP.endsWith(TELEFONO.tel.slice(1))).toBe(true)
  })

  it('rifiuta un numero che non è E.164', () => {
    for (const n of ['0825 1728148', '3908251728148', '+39 0825 1728148', '+39']) {
      expect(() => linkWhatsApp(n)).toThrow()
    }
  })
})
