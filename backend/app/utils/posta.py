"""Un indirizzo email, scritto sempre allo stesso modo.

Le caselle di posta non distinguono maiuscole e minuscole, il database sì:
`Maria@…` proposto dalla tastiera del telefono dava «Email o password non
validi» a chi si era registrata come `maria@…`, e registrandosi di nuovo
nasceva un secondo account per la stessa casella. Quindi: minuscolo in
ingresso (`Email` negli schemi) e minuscolo in tabella (`@validates` sui
modelli), così il confronto esatto torna a essere giusto.
"""
from typing import Annotated, Optional

from pydantic import AfterValidator, EmailStr

Email = Annotated[EmailStr, AfterValidator(str.lower)]


def normalizza_email(valore: Optional[str]) -> Optional[str]:
    return valore.strip().lower() if valore else valore
