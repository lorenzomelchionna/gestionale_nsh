import type { QueryClient } from '@tanstack/react-query'

const rinfresca = (qc: QueryClient, chiavi: string[]) =>
  Promise.all(chiavi.map(k => qc.invalidateQueries({ queryKey: [k] })))

/**
 * Un appuntamento è cambiato: tutte le schermate che lo mostrano, non solo
 * quella da cui lo si è toccato. Confermare dal calendario lasciava il
 * numero vecchio su «In attesa», e viceversa.
 */
export const aggiornaAppuntamenti = (qc: QueryClient) => rinfresca(qc, [
  'appointments', 'appointments-list', 'pending-appointments',
  'client-appointments', 'dashboard-stats',
])

/** Sono entrati o usciti dei soldi: Cassa e Dashboard. */
export const aggiornaIncassi = (qc: QueryClient) => rinfresca(qc, [
  'payments', 'dashboard-stats', 'revenue-chart', 'yearly-chart',
])
