import { describe, expect, it } from 'vitest'
import { RETE_ASSENTE, SERVIZIO_GIU, testoErrore } from './errori'

const http = (status: number, detail?: unknown) => ({ request: {}, response: { status, data: { detail } } })

describe('testoErrore', () => {
  it('la frase del server passa così com\'è', () => {
    expect(testoErrore(http(400, 'Email già registrata'), 'x')).toBe('Email già registrata')
  })
  it('l\'elenco di un 422 diventa una frase per campo, senza doppioni', () => {
    const testo = testoErrore(http(422, [
      { loc: ['body', 'phone'], msg: 'Value error' },
      { loc: ['body', 'dati', 'phone'], msg: 'Value error' },
      { loc: ['body', 'birth_date'], msg: 'Value error' },
    ]), 'x')
    expect(testo).toMatch(/telefono/)
    expect(testo).toMatch(/nascita/)
    expect(testo.match(/telefono/g)).toHaveLength(1)
  })
  it('un campo che non conosciamo resta comunque una stringa', () => {
    expect(testoErrore(http(422, [{ loc: ['body', 'boh'] }, null]), 'x')).toMatch(/non sono validi/)
  })
  it('rete assente e server giù non sono la stessa cosa', () => {
    expect(testoErrore({ request: {} }, 'x')).toBe(RETE_ASSENTE)
    expect(testoErrore(http(502, '<html>'), 'x')).toBe(SERVIZIO_GIU)
  })
  it('un errore nostro non dà la colpa alla rete', () => {
    expect(testoErrore(new TypeError('boh'), 'predefinito')).toBe('predefinito')
  })
})
