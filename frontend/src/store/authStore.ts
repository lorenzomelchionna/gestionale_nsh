import { create } from 'zustand'
import { persist } from 'zustand/middleware'
import type { User } from '@/types'
import { setTokens, clearTokens, quandoSessioneFinisce, rileggiTokens, sessioneAperta } from '@/services/api'
import { queryClient } from '@/services/cache'
import { spegniOffline } from '@/offline/registra'
import type { TokenResponse } from '@/types'

interface AuthState {
  user: User | null
  isAuthenticated: boolean
  login: (tokens: TokenResponse, user: User) => void
  logout: () => void
  setUser: (user: User) => void
}

export const useAuthStore = create<AuthState>()(
  persist(
    (set) => ({
      user: null,
      isAuthenticated: false,
      login: (tokens, user) => {
        setTokens(tokens)
        set({ user, isAuthenticated: true })
      },
      logout: () => {
        clearTokens()
        void spegniOffline()
        set({ user: null, isAuthenticated: false })
      },
      setUser: (user) => set({ user }),
    }),
    {
      name: 'auth-storage',
      partialize: (state) => ({ user: state.user, isAuthenticated: state.isAuthenticated }),
    }
  )
)

// Cambia la persona, anche da un'altra scheda: via i dati di quella di prima.
useAuthStore.subscribe((ora, prima) => {
  if (ora.user?.id !== prima.user?.id) queryClient.clear()
})

quandoSessioneFinisce(() => useAuthStore.getState().logout())

/** «Collegato» senza token è un gestionale vuoto dove ogni richiesta è
    rifiutata e niente rimanda all'accesso: meglio andarci subito. */
const senzaTokenEsci = () => {
  if (useAuthStore.getState().isAuthenticated && !sessioneAperta()) useAuthStore.getState().logout()
}
senzaTokenEsci()

// Uscire in una scheda chiude anche le altre: senza, continuavano a lavorare
// coi token in memoria e riscrivevano sul dispositivo l'agenda appena tolta.
// L'evento arriva solo alle schede diverse da quella che ha scritto.
if (typeof window !== 'undefined') {
  window.addEventListener('storage', e => {
    if (e.key === null || e.key === 'access_token' || e.key === 'refresh_token') rileggiTokens()
    if (e.key === null || e.key === 'auth-storage') {
      void Promise.resolve(useAuthStore.persist.rehydrate()).then(senzaTokenEsci)
    }
  })
}
