"""Cercare una cliente anche quando il nome non è scritto giusto.

Due passi, in quest'ordine:

1. **quello che c'è scritto**, senza guardare accenti e maiuscole: «Nicolo»
   trova «Nicolò». Vale su nome, cognome, nome e cognome insieme nei due
   versi, telefono ed email;
2. solo se il primo passo non trova **niente**, i nomi che somigliano
   («Esposto» trova «Esposito»), dal più vicino. Solo allora, perché
   altrimenti chi cerca «Mario» si troverebbe in elenco ogni Maria e ogni
   Marino.

Usa le estensioni `unaccent` e `pg_trgm` di Postgres (migration
`d2f6a8c1e473`). Nessun indice: `unaccent` non è «immutable», quindi ne
servirebbe una copia dichiarata tale, e su una rubrica di salone la lettura
intera della tabella costa pochi millisecondi.
"""
from __future__ import annotations

import re

from sqlalchemy import ColumnElement, Select, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.client import Client

#: Da qui in su due nomi si somigliano (0 = niente in comune, 1 = uguali).
#: 0,4 prende una lettera sbagliata o mancante anche nei nomi corti
#: («Lisa» / «Luisa» vale 0,40).
SOGLIA = 0.4
#: Sotto le tre lettere somiglia tutto a tutto.
MINIMO_LETTERE = 3


def _piano(espressione):
    return func.lower(func.unaccent(espressione))


_NOME = Client.first_name + " " + Client.last_name
_NOME_ROVESCIO = Client.last_name + " " + Client.first_name


#: Sotto le tre cifre un numero somiglia a tutti.
MINIMO_CIFRE = 3


def _stesse_cifre(testo: str) -> list[ColumnElement[bool]]:
    """Un telefono si scrive con gli spazi, a database di solito non ne ha (le
    schede più vecchie sì): si confrontano le sole cifre."""
    if any(c.isalpha() or c == "@" for c in testo):
        return []
    cifre = re.sub(r"\D", "", testo)
    if len(cifre) < MINIMO_CIFRE:
        return []
    return [func.regexp_replace(Client.phone, r"\D", "", "g").like(f"%{cifre}%")]


def _contiene(testo: str) -> ColumnElement[bool]:
    modello = func.unaccent(f"%{testo}%")
    return or_(
        *_stesse_cifre(testo),
        func.unaccent(_NOME).ilike(modello),
        func.unaccent(_NOME_ROVESCIO).ilike(modello),
        Client.phone.ilike(f"%{testo}%"),
        Client.email.ilike(f"%{testo}%"),
    )


def _somiglianza(testo: str):
    return func.word_similarity(_piano(testo), _piano(_NOME))


def _si_puo_sbagliare(testo: str) -> bool:
    """Solo i nomi: un telefono o un indirizzo «simile» è di un'altra."""
    return (
        sum(c.isalpha() for c in testo) >= MINIMO_LETTERE
        and not any(c.isdigit() or c == "@" for c in testo)
    )


async def filtra(db: AsyncSession, q: Select, testo: str) -> Select:
    """`q` ristretta alle clienti cercate e ordinata."""
    alfabetico = (Client.last_name, Client.first_name, Client.id)
    testo = testo.strip()
    if not testo:
        return q.order_by(*alfabetico)

    esatta = q.where(_contiene(testo))
    trovate = (await db.execute(select(esatta.exists()))).scalar_one()
    if trovate or not _si_puo_sbagliare(testo):
        return esatta.order_by(*alfabetico)

    vicinanza = _somiglianza(testo)
    return q.where(vicinanza >= SOGLIA).order_by(vicinanza.desc(), *alfabetico)
