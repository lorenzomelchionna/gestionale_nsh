"""Riconoscere un'operazione ripetuta.

In magazzino la linea è debole: si tocca «Incassa 12 €», il server registra, la
risposta si perde e l'app mostra un errore. Chi ritocca registrava un secondo
incasso. L'app manda con ogni operazione un codice inventato da lei, uguale nei
tentativi successivi: la seconda volta il server risponde con quello che ha già
fatto. Senza codice — il sito, le app di prima — è tutto come sempre.
"""
from datetime import datetime, timedelta, timezone
from typing import Annotated, Optional

from fastapi import Header, HTTPException
from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.operazione import Operazione

GIORNI = 7

CodiceOperazione = Annotated[Optional[str], Header(
    alias="X-Operazione",
    description="Codice unico dell'operazione, uguale nei tentativi successivi",
)]


async def gia_fatta(db: AsyncSession, codice: Optional[str], user_id: int, tipo: str) -> Optional[int]:
    """L'id di quello che questo codice ha già creato, o `None` se è nuovo.

    Va chiamata prima di scrivere: se il primo tentativo è ancora in corso il
    secondo aspetta qui il suo commit. Un rollback cancella anche il codice,
    quindi un'operazione rifiutata si può riprovare.
    """
    if not codice:
        return None
    if len(codice) > 64:
        raise HTTPException(status_code=422, detail="Codice dell'operazione troppo lungo")
    nuova = await db.execute(
        insert(Operazione).values(codice=codice, user_id=user_id, tipo=tipo)
        .on_conflict_do_nothing(index_elements=[Operazione.codice])
    )
    if nuova.rowcount:
        return None
    prima = (await db.execute(select(Operazione).where(Operazione.codice == codice))).scalar_one()
    if (prima.user_id, prima.tipo) != (user_id, tipo) or prima.id_oggetto is None:
        raise HTTPException(status_code=409, detail="Operazione non riconosciuta: riprova da capo")
    return prima.id_oggetto


async def ricorda(db: AsyncSession, codice: Optional[str], id_oggetto: int) -> None:
    if codice:
        await db.execute(
            update(Operazione).where(Operazione.codice == codice).values(id_oggetto=id_oggetto)
        )


async def pulisci(db: AsyncSession) -> int:
    limite = datetime.now(timezone.utc) - timedelta(days=GIORNI)
    return (await db.execute(delete(Operazione).where(Operazione.creata_il < limite))).rowcount
