"""Cosa può fare chi è entrato, detto per funzioni e non per ruolo.

L'app chiede «questa persona può incassare?» e non «è admin?». Il giorno che i
ruoli diventano quattro, i telefoni con la versione vecchia continuano a
mostrare i pulsanti giusti.

**Non è il controllo dei permessi**: quello resta sulle rotte. Serve solo a
non mostrare pulsanti che risponderebbero 403. Per non far divergere le due
cose ogni funzione nomina una rotta vera, e `tests/test_app.py` controlla che
il livello scritto qui sia quello della rotta.
"""
from typing import Union

from app.models.client import ClientAccount
from app.models.user import User, UserRole

#: funzione → (livello, metodo, rotta)
FUNZIONI: dict[str, tuple[str, str, str]] = {
    "agenda.leggere": ("staff", "GET", "/api/admin/appointments"),
    "appuntamenti.modificare": ("staff", "PUT", "/api/admin/appointments/{appointment_id}"),
    "richieste.gestire": ("staff", "POST", "/api/admin/appointments/{appointment_id}/confirm"),
    "chat.leggere": ("staff", "GET", "/api/admin/chat/conversations"),
    "chat.rispondere": ("staff", "POST", "/api/admin/chat/conversations/{conversation_id}/reply"),
    "chat.eliminare": ("admin", "DELETE", "/api/admin/chat/conversations/{conversation_id}"),
    "clienti.leggere": ("staff", "GET", "/api/admin/clients"),
    "clienti.modificare": ("admin", "PUT", "/api/admin/clients/{client_id}"),
    "incassi.registrare": ("admin", "POST", "/api/admin/appointments/{appointment_id}/checkout"),
    "prodotti.gestire": ("admin", "POST", "/api/admin/products/movements"),
    "prodotti.vendere": ("admin", "POST", "/api/admin/payments"),
    "servizi.modificare": ("admin", "PUT", "/api/admin/services/{service_id}"),
    "assenze.gestire": ("admin", "POST", "/api/admin/absences"),
    "team.leggere": ("admin", "GET", "/api/admin/team"),
    "dashboard.leggere": ("admin", "GET", "/api/admin/dashboard/stats"),
    "dispositivi.gestire": ("admin", "DELETE", "/api/admin/team/{user_id}/app-sessions/{session_id}"),
    "prenotazioni.proprie": ("client", "GET", "/api/public/appointments"),
}


def funzioni_di(persona: Union[User, ClientAccount]) -> list[str]:
    if not isinstance(persona, User):
        livelli = {"client"}
    elif persona.role == UserRole.admin:
        livelli = {"staff", "admin"}
    else:
        livelli = {"staff"}
    return [nome for nome, (livello, _, _) in FUNZIONI.items() if livello in livelli]
