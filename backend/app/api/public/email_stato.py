"""Webhook degli stati delle email: Brevo dice se un'email è arrivata.

Senza, il registro dei messaggi sa soltanto che Brevo ha *accettato* l'email,
e «perché non mi è arrivata la conferma?» resta senza risposta: indirizzo
sbagliato, casella che non esiste e consegna riuscita sembrano uguali.

È un indirizzo pubblico per forza (Brevo non ha le nostre credenziali), ma a
differenza di Twilio Brevo non firma il corpo: manda un segreto fisso
nell'header `Authorization: Bearer …`, configurato quando si crea il webhook.
Il controllo si fa **prima** di leggere il corpo, quindi chi non ha il
segreto non fa lavorare il server oltre il confronto di una stringa.

Il segreto sta nell'header e non nell'URL di proposito: un URL finisce nei
log di accesso e nella cronologia, l'header `Authorization` è oscurato dal
filtro dei log (`FiltroSegreti`).
"""
import asyncio
import hmac
import json
import logging
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import evento
from app.config import settings
from app.database import get_db
from app.services.registro import aggiorna_stato_email

router = APIRouter(prefix="/email", tags=["Email"])

log = logging.getLogger("nsh.email")

# Un evento singolo sta sotto 2 kB. Con i webhook «batched» Brevo ne manda
# un elenco: 256 kB e 200 eventi bastano e avanzano per un salone, e un
# elenco più lungo si tronca invece di rifiutarlo (Brevo ritenterebbe tutto).
MAX_CORPO_BYTES = 256 * 1024
MAX_EVENTI = 200

# Quanto si aspetta la riga del registro, in secondi.
ATTESA_SALVATAGGIO = 2.0


def _autorizzato(request: Request) -> bool:
    atteso = settings.BREVO_WEBHOOK_TOKEN
    intestazione = request.headers.get("authorization", "")
    tipo, _, valore = intestazione.partition(" ")
    if tipo.lower() != "bearer" or not valore:
        return False
    return hmac.compare_digest(valore.strip().encode(), atteso.encode())


async def _corpo_limitato(request: Request) -> Optional[bytes]:
    pezzi: list[bytes] = []
    totale = 0
    async for pezzo in request.stream():
        totale += len(pezzo)
        if totale > MAX_CORPO_BYTES:
            return None
        pezzi.append(pezzo)
    return b"".join(pezzi)


@router.post("/stato", status_code=status.HTTP_204_NO_CONTENT)
async def email_stato(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Brevo comunica com'è andata un'email: consegnata, rimbalzata,
    bloccata. Aggiorna la riga del registro dei messaggi."""
    if not settings.BREVO_WEBHOOK_TOKEN:
        # Spento finché non c'è un segreto: senza, chiunque potrebbe segnare
        # come «consegnata» un'email mai arrivata.
        return Response(status_code=status.HTTP_404_NOT_FOUND)

    if not _autorizzato(request):
        evento("webhook_non_autorizzato", logging.WARNING, percorso=request.url.path)
        return Response(status_code=status.HTTP_401_UNAUTHORIZED)

    corpo = await _corpo_limitato(request)
    if corpo is None:
        evento(
            "webhook_corpo_troppo_grande",
            logging.WARNING,
            percorso=request.url.path,
            limite_byte=MAX_CORPO_BYTES,
        )
        return Response(status_code=status.HTTP_413_CONTENT_TOO_LARGE)

    try:
        dati = json.loads(corpo)
    except ValueError:
        return Response(status_code=status.HTTP_400_BAD_REQUEST)

    eventi = dati if isinstance(dati, list) else [dati]
    if len(eventi) > MAX_EVENTI:
        log.warning("webhook Brevo troncato", extra={"eventi": len(eventi), "tenuti": MAX_EVENTI})
        eventi = eventi[:MAX_EVENTI]

    mancanti = [e for e in eventi if await aggiorna_stato_email(db, e) is False]
    if mancanti:
        # L'esito può arrivare prima che chi ha mandato abbia finito di
        # scrivere la riga del registro: si guarda un'altra volta.
        await asyncio.sleep(ATTESA_SALVATAGGIO)
        for e in mancanti:
            await aggiorna_stato_email(db, e)
    # 204 anche per un messaggio che non conosciamo o un evento che
    # ignoriamo (aperture, clic): Brevo ritenta sugli errori, e quelli non
    # diventeranno mai noti.
    return Response(status_code=status.HTTP_204_NO_CONTENT)
