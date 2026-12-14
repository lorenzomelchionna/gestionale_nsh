/** Confronto fra due versioni «MAGGIORE.MINORE.CORREZIONE». */
function numeri(v: string): number[] | null {
  const m = /^v?(\d+)\.(\d+)\.(\d+)$/.exec(v.trim())
  return m ? m.slice(1).map(Number) : null
}

/**
 * La versione servita, se è **più nuova** di quella che gira in questa
 * pagina; altrimenti `null`.
 *
 * Solo più nuova, non diversa: durante un deploy il vecchio e il nuovo
 * frontend possono rispondere a turno per qualche secondo, e una pagina già
 * aggiornata non deve sentirsi dire di «aggiornarsi» alla versione di prima.
 * Un valore che non è una versione (file rotto, pagina d'errore) non fa
 * comparire niente.
 */
export function versioneNuova(corrente: string, servita: unknown): string | null {
  if (typeof servita !== 'string') return null
  const a = numeri(corrente)
  const b = numeri(servita)
  if (!a || !b) return null
  for (let i = 0; i < 3; i++) {
    if (b[i] > a[i]) return `v${b.join('.')}`
    if (b[i] < a[i]) return null
  }
  return null
}
