"""Caratteri che un testo scritto a mano non dovrebbe avere."""
import re
from typing import Optional

# I caratteri di controllo tranne a capo e tabulazione. Arrivano da un incolla;
# lo zero PostgreSQL lo rifiuta, gli altri bloccano il file Excel.
_CONTROLLI = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")


def senza_controlli(testo: Optional[str]) -> Optional[str]:
    return _CONTROLLI.sub("", testo) if isinstance(testo, str) else testo
