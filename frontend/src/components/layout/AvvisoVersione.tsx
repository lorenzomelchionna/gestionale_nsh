import { useEffect, useState } from 'react'
import { RefreshCw } from 'lucide-react'
import { versioneNuova } from '@/utils/versione'

/**
 * La fascia «è uscita una versione nuova» in cima al gestionale.
 *
 * Una pagina aperta tiene in memoria il codice con cui è partita: dopo un
 * rilascio il server serve la versione nuova, ma chi ha il gestionale aperto
 * da giorni (gli iPad e i telefoni del salone) continua a usare la vecchia
 * finché non ricarica, e non ha modo di saperlo. Il 2026-12-14 Lorenzo non
 * vedeva le frecce della dashboard appena rilasciate per questo.
 *
 * Il build scrive `/versione.json` (vedi `vite.config.ts`); qui lo si rilegge
 * ogni 5 minuti e quando si torna sulla scheda. Non ricarica da solo: chi sta
 * scrivendo una scheda o un appuntamento perderebbe quello che ha scritto.
 */
const OGNI_MS = 5 * 60_000
const CORRENTE = __APP_VERSION__

export function AvvisoVersione() {
  const [nuova, setNuova] = useState<string | null>(null)

  useEffect(() => {
    // In sviluppo il file non c'è e Vite ricarica da sé.
    if (!import.meta.env.PROD) return
    let attivo = true
    const controlla = async () => {
      if (document.visibilityState !== 'visible' || !navigator.onLine) return
      try {
        // `no-store` e il parametro: né il browser né un proxy devono
        // rispondere con una copia, è l'unica cosa che conta qui.
        const r = await fetch(`/versione.json?t=${Date.now()}`, { cache: 'no-store' })
        if (!r.ok) return
        const { versione } = await r.json() as { versione?: unknown }
        const v = versioneNuova(CORRENTE, versione)
        if (attivo && v) setNuova(v)
      } catch { /* senza rete o file illeggibile: si riprova al prossimo giro */ }
    }
    void controlla()
    const timer = window.setInterval(controlla, OGNI_MS)
    document.addEventListener('visibilitychange', controlla)
    return () => {
      attivo = false
      window.clearInterval(timer)
      document.removeEventListener('visibilitychange', controlla)
    }
  }, [])

  if (!nuova) return null
  return (
    <div role="status" className="flex flex-wrap items-center gap-x-3 gap-y-2 border-b border-primary bg-primary/15 px-4 py-2.5 text-[13px] text-foreground">
      <RefreshCw className="w-4 h-4 shrink-0 text-primary" />
      <span className="flex-1 min-w-[12rem]">
        <strong>È uscita la versione {nuova} del gestionale.</strong> Ricarica la pagina per usarla
        (stai usando la v{CORRENTE}).
      </span>
      <button type="button" onClick={() => window.location.reload()} className="btn-primary btn-sm">
        Ricarica
      </button>
    </div>
  )
}
