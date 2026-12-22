import { beforeEach, describe, expect, it, vi } from 'vitest'
import { AxiosError, type AxiosResponse, type InternalAxiosRequestConfig } from 'axios'

// Il rinnovo dell'accesso: quando si esce davvero, e quando no. Qui non c'è
// un browser, quindi memoria e indirizzo sono finti.
const memoria = new Map<string, string>()
const posto = { href: '', pathname: '/booking/new', search: '', assign: vi.fn() }

/** Cosa risponde il rinnovo: uno stato, o `null` se la rete è caduta. */
let rinnovo: number | null
let rinnovi: number

const rispondi = (config: InternalAxiosRequestConfig, status: number, data: unknown) => {
  const response = { status, data, headers: {}, config, statusText: '' } as AxiosResponse
  if (status < 400) return Promise.resolve(response)
  return Promise.reject(new AxiosError('errore', undefined, config, {}, response))
}

async function carica() {
  vi.resetModules()
  const ax = (await import('axios')).default
  ax.defaults.adapter = async config => {
    if (config.url?.endsWith('/auth/refresh')) {
      rinnovi++
      if (rinnovo === null) throw new AxiosError('Network Error', 'ERR_NETWORK', config, {})
      return rispondi(config, rinnovo, { access_token: 'nuovo', refresh_token: 'r2' })
    }
    const buono = config.headers.Authorization === 'Bearer nuovo'
    return rispondi(config, buono ? 200 : 401, { items: [], pages: 1 })
  }
  const api = await import('./api')
  const { useAuthStore } = await import('@/store/authStore')
  const pub = await import('./publicApi')
  return { api, useAuthStore, pub }
}

beforeEach(() => {
  memoria.clear()
  rinnovi = 0
  posto.href = ''
  posto.assign.mockClear()
  vi.stubGlobal('localStorage', {
    getItem: (k: string) => memoria.get(k) ?? null,
    setItem: (k: string, v: string) => { memoria.set(k, v) },
    removeItem: (k: string) => { memoria.delete(k) },
  })
  vi.stubGlobal('window', { location: posto, addEventListener: vi.fn(), localStorage })
  memoria.set('access_token', 'scaduto')
  memoria.set('refresh_token', 'r1')
  memoria.set('nsh-agenda-offline', '{}')
  memoria.set('auth-storage', JSON.stringify({ state: { user: { id: 1 }, isAuthenticated: true }, version: 0 }))
  memoria.set('client_token', 'scaduto')
  memoria.set('client_refresh_token', 'c1')
})

describe('gestionale: rinnovo della sessione', () => {
  it.each([null, 429, 502])('se il rinnovo cade (%s) si resta dentro, con la copia offline', async stato => {
    rinnovo = stato
    const { api, useAuthStore } = await carica()
    const errore = await api.getServices().catch(e => e)
    expect(errore.response?.status).toBe(stato ?? undefined)
    expect(memoria.get('refresh_token')).toBe('r1')
    expect(memoria.has('nsh-agenda-offline')).toBe(true)
    expect(useAuthStore.getState().isAuthenticated).toBe(true)
    expect(posto.href).toBe('')
  })

  it('se il server dice di no si esce davvero, stato compreso', async () => {
    rinnovo = 401
    const { api, useAuthStore } = await carica()
    await api.getServices().catch(() => {})
    expect(memoria.has('refresh_token')).toBe(false)
    expect(memoria.has('nsh-agenda-offline')).toBe(false)
    expect(useAuthStore.getState().isAuthenticated).toBe(false)
    expect(posto.href).toBe('/login')
  })

  it('più richieste scadute insieme fanno un rinnovo solo', async () => {
    rinnovo = 200
    const { api } = await carica()
    await Promise.all([api.getServices(), api.getServices(), api.getServices()])
    expect(rinnovi).toBe(1)
    expect(memoria.get('access_token')).toBe('nuovo')
  })

  it('«collegato» senza token non resta collegato', async () => {
    memoria.delete('refresh_token')
    const { useAuthStore } = await carica()
    expect(useAuthStore.getState().isAuthenticated).toBe(false)
  })
})

describe('portale: rinnovo della sessione', () => {
  it('senza rete la cliente resta dentro', async () => {
    rinnovo = null
    const { pub } = await carica()
    await expect(pub.getMyAppointments()).rejects.toThrow('Network Error')
    expect(memoria.get('client_refresh_token')).toBe('c1')
    expect(posto.assign).not.toHaveBeenCalled()
  })

  it('con la sessione finita va all\'accesso e poi torna qui', async () => {
    rinnovo = 401
    const { pub } = await carica()
    void pub.getMyAppointments()
    await vi.waitFor(() => expect(posto.assign).toHaveBeenCalled())
    expect(memoria.has('client_refresh_token')).toBe(false)
  })
})

