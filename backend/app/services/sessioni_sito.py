"""I token del sito, per lo staff e per le clienti.

A differenza di quelli dell'app non hanno una riga in tabella: sono firmati e
valgono fino a scadenza. Prima questo voleva dire che cambiare la password non
buttava fuori nessuno, e un refresh token copiato si rinnovava senza fine.

Ora ogni token porta `v`, la versione delle sessioni di quella persona
(`versione_sessioni`). Cambiare password o spegnere l'accesso la aumenta
(`sessioni_app.chiudi_tutte`), e tutti i token di prima smettono di valere.

I token emessi prima che `v` esistesse contano come versione 0, che è quella
di partenza: il rilascio non scollega nessuno, il primo cambio password sì.
"""
from typing import Union

from app.models.client import ClientAccount
from app.models.user import User
from app.schemas.common import TokenResponse
from app.utils.auth import create_access_token, create_refresh_token


def token_per(soggetto: Union[User, ClientAccount]) -> TokenResponse:
    # `type: client` è il confine fra clienti e staff: vedi `dependencies.py`.
    extra = {"role": soggetto.role} if isinstance(soggetto, User) else {"type": "client"}
    extra["v"] = soggetto.versione_sessioni
    return TokenResponse(
        access_token=create_access_token(soggetto.id, extra),
        refresh_token=create_refresh_token(soggetto.id, extra),
    )


def versione_valida(payload: dict, soggetto: Union[User, ClientAccount]) -> bool:
    return payload.get("v", 0) == soggetto.versione_sessioni
