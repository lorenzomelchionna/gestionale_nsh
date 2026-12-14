import { describe, expect, it } from 'vitest'
import { versioneNuova } from './versione'

describe('versioneNuova', () => {
  it('segnala una versione più nuova', () => {
    expect(versioneNuova('1.13.0', '1.13.1')).toBe('v1.13.1')
    expect(versioneNuova('1.13.0', '1.14.0')).toBe('v1.14.0')
    expect(versioneNuova('1.13.9', '2.0.0')).toBe('v2.0.0')
    expect(versioneNuova('1.9.0', '1.10.0')).toBe('v1.10.0') // numeri, non testo
  })

  it('tace sulla stessa versione', () => {
    expect(versioneNuova('1.13.0', '1.13.0')).toBeNull()
  })

  it('tace su una versione più vecchia (deploy a metà)', () => {
    expect(versioneNuova('1.13.1', '1.13.0')).toBeNull()
    expect(versioneNuova('1.10.0', '1.9.9')).toBeNull()
  })

  it('tace su un valore che non è una versione', () => {
    for (const v of [undefined, null, 42, '', '<!doctype html>', '1.13', 'v1.13.x']) {
      expect(versioneNuova('1.13.0', v)).toBeNull()
    }
  })

  it('accetta la v davanti', () => {
    expect(versioneNuova('v1.13.0', 'v1.13.1')).toBe('v1.13.1')
  })
})
