"""Mandare un messaggio a molte clienti: una volta sola a ognuna.

La pagina Messaggi crea l'invio e il worker lo lavora a piccoli gruppi. Le
regole che contano sono tre:

- **lo stato si scrive prima di spedire**, quindi un worker che muore a metà
  non rispedisce a chi forse l'ha già avuto;
- **un gruppo per volta**, poi il compito si rimette in coda: il worker è uno
  solo, e un invio a trecento clienti non deve tenere fermi per dieci minuti
  conferme e promemoria;
- **lo stesso messaggio, allo stesso gruppo, nello stesso giorno** va
  confermato: ripremere «Invia» non basta.
"""
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import case, delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.client import Client
from app.models.invio_massa import (
    InvioDestinatario, InvioMassa, StatoDestinatario, StatoInvio,
)
from app.services.registro import CONSERVAZIONE_GIORNI

PER_GIRO = 10
FINESTRA_DOPPIONE = timedelta(hours=24)
# Più di quanto duri un giro lento: chi è fermo da così tanto non lo sta
# lavorando nessuno.
FERMO_DA = timedelta(minutes=10)

# Chiave del blocco consultivo: due «Invia» insieme si mettono in fila, e il
# secondo trova il primo.
_BLOCCO = 7_203_118


class GiaInviato(Exception):
    def __init__(self, invio: InvioMassa):
        self.invio = invio
        super().__init__("messaggio già inviato")


async def crea(
    db: AsyncSession, *, user_id: int, canale: str, oggetto: str, testo: str,
    filtro: dict, client_ids: list[int], ripeti: bool = False,
) -> InvioMassa:
    """Registra l'invio e le sue destinatarie. Non spedisce niente."""
    await db.execute(select(func.pg_advisory_xact_lock(_BLOCCO)))
    if not ripeti:
        recenti = (await db.execute(
            select(InvioMassa).where(
                InvioMassa.creato_il > datetime.now(timezone.utc) - FINESTRA_DOPPIONE,
                InvioMassa.canale == canale,
                InvioMassa.oggetto == oggetto,
                InvioMassa.testo == testo,
            ).order_by(InvioMassa.id.desc())
        )).scalars().all()
        for invio in recenti:
            if invio.filtro == filtro:
                raise GiaInviato(invio)

    invio = InvioMassa(
        user_id=user_id, canale=canale, oggetto=oggetto, testo=testo, filtro=filtro,
        stato=StatoInvio.in_corso.value,
    )
    db.add(invio)
    await db.flush()
    db.add_all(InvioDestinatario(invio_id=invio.id, client_id=c) for c in dict.fromkeys(client_ids))
    await db.flush()
    return invio


async def lavora(db: AsyncSession, invio_id: int, quanti: int = PER_GIRO) -> bool:
    """Spedisce al prossimo gruppo. Vero se resta ancora qualcuno."""
    from app.utils.notifications import notify_custom

    invio = await db.get(InvioMassa, invio_id)
    if invio is None or invio.stato == StatoInvio.finito.value:
        return False

    for _ in range(quanti):
        # `skip_locked`: due compiti sullo stesso invio prendono righe diverse.
        riga = (await db.execute(
            select(InvioDestinatario)
            .where(
                InvioDestinatario.invio_id == invio_id,
                InvioDestinatario.stato == StatoDestinatario.da_inviare.value,
            )
            .order_by(InvioDestinatario.id).limit(1)
            .with_for_update(skip_locked=True)
        )).scalar_one_or_none()
        if riga is None:
            break
        riga.stato = StatoDestinatario.in_invio.value
        invio.aggiornato_il = datetime.now(timezone.utc)
        await db.commit()

        cliente = await db.get(Client, riga.client_id) if riga.client_id else None
        # Eliminata o unita a un'altra dopo che l'invio è partito.
        if cliente is None or not cliente.is_active:
            riga.stato = StatoDestinatario.saltato.value
        else:
            riga.email_ok, riga.whatsapp_ok = await notify_custom(
                db, cliente, invio.oggetto, invio.testo, channel=invio.canale
            )
            esiti = (riga.email_ok, riga.whatsapp_ok)
            riga.stato = (
                StatoDestinatario.inviato if True in esiti
                else StatoDestinatario.errore if False in esiti
                else StatoDestinatario.saltato
            ).value
        await db.commit()

    restano = (await db.execute(
        select(func.count()).select_from(InvioDestinatario).where(
            InvioDestinatario.invio_id == invio_id,
            InvioDestinatario.stato == StatoDestinatario.da_inviare.value,
        )
    )).scalar_one()
    if not restano:
        invio.stato = StatoInvio.finito.value
        invio.aggiornato_il = datetime.now(timezone.utc)
        await db.commit()
    return bool(restano)


async def fermi(db: AsyncSession, adesso: Optional[datetime] = None) -> list[int]:
    """Gli invii rimasti a metà: worker riavviato, o Redis giù al momento di accodarli."""
    limite = (adesso or datetime.now(timezone.utc)) - FERMO_DA
    return list((await db.execute(
        select(InvioMassa.id).where(
            InvioMassa.stato == StatoInvio.in_corso.value, InvioMassa.aggiornato_il < limite,
        ).order_by(InvioMassa.id)
    )).scalars())


async def conteggi(db: AsyncSession, ids: list[int]) -> dict[int, dict[str, int]]:
    """A che punto è ogni invio."""
    D = InvioDestinatario

    def quanti(condizione):
        return func.coalesce(func.sum(case((condizione, 1), else_=0)), 0)

    righe = (await db.execute(
        select(
            D.invio_id,
            func.count().label("totale"),
            quanti(D.stato == StatoDestinatario.da_inviare.value).label("da_inviare"),
            quanti(D.stato == StatoDestinatario.in_invio.value).label("in_invio"),
            quanti(D.stato == StatoDestinatario.inviato.value).label("inviati"),
            quanti(D.stato == StatoDestinatario.saltato.value).label("saltati"),
            quanti(D.stato == StatoDestinatario.errore.value).label("errori"),
            quanti(D.email_ok.is_(True)).label("email"),
            quanti(D.whatsapp_ok.is_(True)).label("whatsapp"),
        ).where(D.invio_id.in_(ids)).group_by(D.invio_id)
    )).mappings()
    return {r["invio_id"]: {k: int(v) for k, v in r.items() if k != "invio_id"} for r in righe}


async def ultimi(db: AsyncSession, quanti: int = 5) -> list[InvioMassa]:
    return list((await db.execute(
        select(InvioMassa).order_by(InvioMassa.id.desc()).limit(quanti)
    )).scalars())


async def pulisci(db: AsyncSession, adesso: Optional[datetime] = None) -> int:
    """Via gli invii di più di sei mesi fa, con le loro destinatarie."""
    limite = (adesso or datetime.now(timezone.utc)) - timedelta(days=CONSERVAZIONE_GIORNI)
    risultato = await db.execute(delete(InvioMassa).where(InvioMassa.creato_il < limite))
    await db.flush()
    return risultato.rowcount or 0
