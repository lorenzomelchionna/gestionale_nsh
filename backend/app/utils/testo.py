"""Caratteri che un testo scritto a mano non dovrebbe avere."""
import re
from typing import Optional

# I caratteri di controllo tranne a capo e tabulazione. Arrivano da un incolla;
# lo zero PostgreSQL lo rifiuta, gli altri bloccano il file Excel.
_CONTROLLI = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")


def testo_entro(massimo: int, valore: Optional[str], vuoto_ammesso: bool = False) -> Optional[str]:
    """Per i validatori degli schemi: spazi ai bordi tolti, lunghezza giusta.

    Un validatore e non `Field(max_length=…)` dove lo schema lo usa anche
    l'app: un limite nuovo nel contratto conta come restrizione.
    """
    if valore is None:
        return None
    valore = senza_controlli(valore).strip()
    if not valore and not vuoto_ammesso:
        raise ValueError("Campo obbligatorio")
    if len(valore) > massimo:
        raise ValueError(f"Al massimo {massimo} caratteri")
    return valore


def senza_controlli(testo: Optional[str]) -> Optional[str]:
    return _CONTROLLI.sub("", testo) if isinstance(testo, str) else testo
