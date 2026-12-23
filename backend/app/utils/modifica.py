"""Scrivere su una riga i campi arrivati con una modifica."""
from typing import Any, Mapping

from fastapi import HTTPException
from sqlalchemy import inspect


def applica(riga: Any, dati: Mapping[str, Any]) -> None:
    """Come `setattr` per ogni campo, ma un vuoto su un dato obbligatorio è un
    422. Lasciarlo arrivare al database è un errore 500, che nel messaggio
    riporta la riga intera."""
    colonne = inspect(type(riga)).columns
    for campo, valore in dati.items():
        if valore is None and campo in colonne and not colonne[campo].nullable:
            raise HTTPException(status_code=422, detail=f"Il campo «{campo}» non può essere vuoto")
    for campo, valore in dati.items():
        setattr(riga, campo, valore)
