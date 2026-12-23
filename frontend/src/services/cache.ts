import { QueryClient } from '@tanstack/react-query'

/**
 * I dati già scaricati, tenuti in memoria finché la scheda è aperta.
 *
 * In un file suo perché li svuotano anche i due stati di accesso: le chiavi
 * non dicono di chi sono i dati, e su un tablet condiviso chi entrava dopo
 * vedeva per qualche secondo quelli di chi era uscito.
 */
export const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      retry: 1,
      staleTime: 30_000,
    },
  },
})
