"""Quando il database rifiuta un dato: colpa di chi lo manda, o guasto nostro?"""
import logging
from typing import Optional

from asyncpg.exceptions._base import InterfaceError as ErroreClientAsyncpg
from sqlalchemy.exc import DBAPIError

_FUORI_MISURA = "Un valore è fuori misura o contiene caratteri non ammessi. Controlla i dati."

_PER_CODICE = {
    "22001": "Un testo è troppo lungo. Accorcialo e riprova.",
    "23503": "Un elemento scelto non esiste più. Ricarica la pagina e riprova.",
    "23505": "Esiste già.",
    "23502": "Manca un dato obbligatorio.",
}


def errore_di_chi_scrive(exc: DBAPIError) -> Optional[tuple[int, str, int]]:
    """`(stato, messaggio, livello di log)`, o `None` se è un guasto nostro.

    Le classi sono quelle di PostgreSQL: 22 «dato non valido», 23 «vincolo
    violato». I vincoli restano a livello di errore, con lo stack: qui ci si
    arriva solo se manca un controllo prima, e va aggiunto.
    """
    codice = getattr(exc.orig, "sqlstate", None) or ""
    if codice.startswith("22"):
        return 422, _PER_CODICE.get(codice, _FUORI_MISURA), logging.WARNING
    if codice in _PER_CODICE:
        stato = {"23505": 409, "23503": 409}.get(codice, 422)
        return stato, _PER_CODICE[codice], logging.ERROR
    # asyncpg rifiuta da sé i valori che non entrano nel tipo della colonna,
    # prima di spedirli: niente codice, solo un `ValueError` nella causa.
    causa = getattr(exc.orig, "__cause__", None)
    if isinstance(causa, ErroreClientAsyncpg) and isinstance(causa, ValueError):
        return 422, _FUORI_MISURA, logging.WARNING
    return None
