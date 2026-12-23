import { useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import { notifyWaitlistEntry } from '@/services/api'
import Sheet from '@/components/ui/Sheet'
import { Errore } from '@/components/ui'
import { testoErrore } from '@/utils/errori'
import type { WaitlistEntryWithNames } from '@/types'

/** «Si è liberato un posto»: scriverglielo, o segnare che le si è telefonato. */
export default function AvvisaPostoSheet({ iscrizione: e, onClose, onFatto }: {
  iscrizione: WaitlistEntryWithNames
  onClose: () => void
  onFatto: (esito: string) => void
}) {
  const [testo, setTesto] = useState('')
  const avvisa = useMutation({
    mutationFn: (soloSegna: boolean) =>
      notifyWaitlistEntry(e.id, soloSegna ? { solo_segna: true } : { testo: testo.trim() || undefined }),
    onSuccess: (r, soloSegna) => onFatto(soloSegna
      ? `${e.client_name}: segnata come avvisata.`
      : `Avviso mandato a ${e.client_name} ${r.via.map(v => (v === 'email' ? 'per email' : 'su WhatsApp')).join(' e ')}.`),
  })
  const raggiungibile = e.client_has_email || !!e.client_phone

  return (
    <Sheet
      onClose={onClose}
      title={`Avvisa ${e.client_name}`}
      description={`Si è liberato un posto per ${e.service_name}`}
      footer={
        <>
          <button
            type="button" className="btn-secondary btn-sm"
            disabled={avvisa.isPending} onClick={() => avvisa.mutate(true)}
          >
            L'ho già sentita
          </button>
          <button
            type="submit" form="avvisa-posto" className="btn-primary btn-sm"
            disabled={avvisa.isPending || !raggiungibile}
          >
            {avvisa.isPending ? 'Invio…' : 'Manda l\'avviso'}
          </button>
        </>
      }
    >
      <form
        id="avvisa-posto" className="space-y-4"
        onSubmit={ev => { ev.preventDefault(); avvisa.mutate(false) }}
      >
        <div>
          <label className="label" htmlFor="testo-avviso">Quando e con chi (facoltativo)</label>
          <textarea
            id="testo-avviso" className="input" rows={2} maxLength={500}
            placeholder="Es. giovedì alle 15 con Marco"
            value={testo} onChange={ev => setTesto(ev.target.value)}
          />
        </div>
        <p className="note">
          {!raggiungibile
            ? 'Sulla scheda non ci sono né email né telefono.'
            : e.client_has_email
              ? 'Le arriva per email, e anche su WhatsApp se ci ha scritto nelle ultime 24 ore. Il posto non viene tenuto da parte: prenota lei, o la prenoti tu.'
              : 'Non ha un\'email: su WhatsApp arriva solo se ci ha scritto nelle ultime 24 ore. Altrimenti chiamala.'}
        </p>
        {e.client_phone && (
          <p className="text-sm text-foreground">
            Telefono:{' '}
            <a href={`tel:${e.client_phone}`} className="text-primary-dark underline tabular-nums">{e.client_phone}</a>
          </p>
        )}
        {avvisa.isError && (
          <Errore>{testoErrore(avvisa.error, 'L\'avviso non è partito. Riprova.')}</Errore>
        )}
      </form>
    </Sheet>
  )
}
