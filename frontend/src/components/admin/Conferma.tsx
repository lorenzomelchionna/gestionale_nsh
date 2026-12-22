import Sheet from '@/components/ui/Sheet'

/** «Sei sicura?» prima di un gesto che non si annulla, con l'errore se non va. */
export default function Conferma({
  titolo, children, azione, inCorso, errore, disabilitata, onConferma, onClose,
}: {
  titolo: string
  children: React.ReactNode
  azione: string
  inCorso: boolean
  errore?: string | null
  disabilitata?: boolean
  onConferma: () => void
  onClose: () => void
}) {
  return (
    <Sheet
      onClose={onClose}
      title={titolo}
      size="sm"
      footer={
        <>
          <button type="button" onClick={onClose} className="btn-secondary btn-sm">Indietro</button>
          <button
            type="button" onClick={onConferma}
            disabled={inCorso || disabilitata}
            className="btn-danger btn-sm disabled:opacity-50"
          >
            {inCorso ? 'Un attimo…' : azione}
          </button>
        </>
      }
    >
      <div className="space-y-3 text-sm text-foreground">
        {children}
        {errore && (
          <p role="alert" className="text-[13px] text-danger border-l-2 border-danger bg-danger/[0.08] px-3 py-2.5">
            {errore}
          </p>
        )}
      </div>
    </Sheet>
  )
}
