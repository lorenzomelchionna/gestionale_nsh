/**
 * Il link che apre la chat WhatsApp col salone, senza dover salvare il
 * numero: salta tutti i modi in cui un numero salvato male fa dire a
 * WhatsApp «non è su WhatsApp» (vedi il TODO, segnalazione del 2026-09-24).
 *
 * `wa.me` vuole il numero internazionale con le sole cifre. Da `+3908251728148`
 * si toglie **solo il `+`**. Mai gli zeri: la FAQ italiana del click-to-chat
 * dice di non includerne, e seguita alla lettera darebbe `398251728148`, che
 * non esiste. Per i fissi italiani lo 0 resta anche dopo il +39.
 */
export function linkWhatsApp(e164: string): string {
  if (!/^\+\d{8,15}$/.test(e164)) {
    throw new Error(`Numero non in formato E.164: ${e164}`)
  }
  return `https://wa.me/${e164.slice(1)}`
}
