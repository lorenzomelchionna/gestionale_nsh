import { useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import { AlertTriangle, Check } from 'lucide-react'
import clsx from 'clsx'
import Sheet from '@/components/ui/Sheet'
import { testoErrore } from '@/utils/errori'

/** «Cambia la mia password», per lo staff e per le clienti. `salva` deve
 *  mettere via i token nuovi: quelli di prima non valgono più. */
export default function CambiaPasswordSheet({ minimo, salva, onClose }: {
  minimo: number
  salva: (attuale: string, nuova: string) => Promise<unknown>
  onClose: () => void
}) {
  const [form, setForm] = useState({ current: '', next: '', confirm: '' })
  const [done, setDone] = useState(false)

  const mut = useMutation({
    mutationFn: () => salva(form.current, form.next),
    onSuccess: () => setDone(true),
  })

  const tooShort = form.next.length > 0 && form.next.length < minimo
  const mismatch = form.confirm.length > 0 && form.next !== form.confirm
  const canSubmit = form.current && form.next.length >= minimo && form.next === form.confirm

  return (
    <Sheet
      onClose={onClose}
      title="Cambia la mia password"
      size="sm"
      footer={
        done ? (
          <button onClick={onClose} className="btn-primary btn-sm">Chiudi</button>
        ) : (
          <>
            <button type="button" onClick={onClose} className="btn-secondary btn-sm">Annulla</button>
            <button
              type="submit" form="own-password-form"
              disabled={mut.isPending || !canSubmit}
              className="btn-primary btn-sm"
            >
              {mut.isPending ? 'Salvataggio...' : 'Cambia password'}
            </button>
          </>
        )
      }
    >
      {done ? (
        <div className="flex items-start gap-2.5 text-[13px] bg-primary/10 text-primary-dark dark:text-primary px-3 py-2.5">
          <Check className="w-4 h-4 shrink-0 mt-0.5" />
          <p>Password cambiata. Qui resti dentro; sugli altri computer e telefoni
            bisogna entrare di nuovo con quella nuova.</p>
        </div>
      ) : (
        <form
          id="own-password-form"
          onSubmit={e => { e.preventDefault(); mut.mutate() }}
          className="space-y-4"
        >
          <div>
            <label htmlFor="pw-attuale" className="label">Password attuale *</label>
            <input
              id="pw-attuale"
              className="input" type="password" autoComplete="current-password" required
              value={form.current}
              onChange={e => setForm({ ...form, current: e.target.value })}
            />
          </div>
          <div>
            <label htmlFor="pw-nuova" className="label">Nuova password *</label>
            <input
              id="pw-nuova"
              className="input" type="password" autoComplete="new-password"
              required minLength={minimo}
              value={form.next}
              onChange={e => setForm({ ...form, next: e.target.value })}
            />
            <p className={clsx('text-xs mt-1.5', tooShort ? 'text-danger' : 'text-muted-foreground')}>
              Almeno {minimo} caratteri.
            </p>
          </div>
          <div>
            <label htmlFor="pw-ripeti" className="label">Ripeti la nuova password *</label>
            <input
              id="pw-ripeti"
              className="input" type="password" autoComplete="new-password" required
              value={form.confirm}
              onChange={e => setForm({ ...form, confirm: e.target.value })}
            />
            {mismatch && (
              <p className="text-xs text-danger mt-1.5">Le due password non coincidono.</p>
            )}
          </div>

          {mut.isError && (
            <p role="alert" className="flex items-start gap-2 text-[13px] text-danger bg-danger/10 px-3 py-2.5">
              <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
              {testoErrore(mut.error, 'Non siamo riusciti a cambiare la password. Riprova.')}
            </p>
          )}
        </form>
      )}
    </Sheet>
  )
}
