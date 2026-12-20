"""Notifiche ai telefoni dello staff.

Due strade, perché l'app non passa dall'App Store:

- **Expo** per l'app Android: si consegna a Expo, che passa a Google.
- **Web push** per la versione da browser (iPhone): si consegna direttamente
  al servizio del browser, cifrato con le chiavi del telefono e firmato con le
  nostre (VAPID).

**Nel testo non c'è mai il nome di una cliente né quello che ha scritto**
(decisione del 2026-12-20): la notifica compare a schermo bloccato e passa da
Expo, Google o Apple. Dice cosa è successo; chi, lo si legge nell'app.

Senza chiavi configurate ogni canale è spento, uno per uno.
"""
import asyncio
import json
import logging
from base64 import urlsafe_b64decode
from datetime import datetime, timezone
from urllib.parse import urlsplit

import http_ece
import httpx
from cryptography.hazmat.primitives.asymmetric import ec
from py_vapid import Vapid02
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.sessione_app import SessioneApp
from app.models.user import User

log = logging.getLogger("nsh.notifiche")

EXPO_INVIO = "https://exp.host/--/api/v2/push/send"
EXPO_RICEVUTE = "https://exp.host/--/api/v2/push/getReceipts"
EXPO_PER_VOLTA = 100

#: Un giorno. Un telefono spento più a lungo trova comunque tutto nell'app, e
#: un «nuova prenotazione» di una settimana prima confonde soltanto.
DURATA_SECONDI = 24 * 3600

TESTI: dict[str, tuple[str, str]] = {
    "messaggio": ("Nuovo messaggio", "Una cliente ha scritto su WhatsApp."),
    "prenotazione": ("Nuova prenotazione", "C'è una richiesta da confermare."),
    "modifica": ("Richiesta di modifica", "Una cliente vuole spostare un appuntamento."),
    "annullamento": ("Appuntamento annullato", "Una cliente ha annullato dal portale."),
}


def expo_acceso() -> bool:
    return bool(settings.EXPO_ACCESS_TOKEN)


def web_acceso() -> bool:
    return bool(settings.VAPID_PRIVATE_KEY)


def _iscritti_staff():
    return (
        select(SessioneApp)
        .join(User, User.id == SessioneApp.user_id)
        .where(
            User.is_active.is_(True),
            SessioneApp.chiusa_il.is_(None),
            SessioneApp.scade_il > datetime.now(timezone.utc),
            SessioneApp.push_indirizzo.is_not(None),
        )
    )


async def staff_iscritto(db: AsyncSession) -> bool:
    """C'è almeno un telefono dello staff da avvisare?"""
    return (await db.execute(_iscritti_staff().limit(1))).scalar_one_or_none() is not None


async def avvisa_staff(db: AsyncSession, tipo: str, id_oggetto: int) -> dict[str, int]:
    """Manda l'avviso a tutti i telefoni dello staff.

    Restituisce le ricevute di Expo (`id ricevuta → id sessione`) da
    controllare più tardi: vedi `controlla_ricevute`.
    """
    if not (expo_acceso() or web_acceso()):
        return {}
    sessioni = (await db.execute(_iscritti_staff())).scalars().all()
    expo = [s for s in sessioni if s.push_canale == "expo"] if expo_acceso() else []
    web = [s for s in sessioni if s.push_canale == "web"] if web_acceso() else []
    if not (expo or web):
        return {}

    titolo, testo = TESTI[tipo]
    avviso = {
        "title": titolo,
        "body": testo,
        # Cosa aprire al tocco. Un id, non un nome.
        "data": {"tipo": tipo, "id": id_oggetto},
        # Dieci messaggi della stessa cliente sono un avviso solo, l'ultimo.
        "tag": f"{tipo}-{id_oggetto}",
    }

    adesso = datetime.now(timezone.utc)
    spariti: list[int] = []
    ricevute: dict[str, int] = {}
    async with httpx.AsyncClient(timeout=10, follow_redirects=False) as http:
        for i in range(0, len(expo), EXPO_PER_VOLTA):
            gruppo = expo[i:i + EXPO_PER_VOLTA]
            nuove, morti = await _manda_expo(http, gruppo, avviso)
            ricevute.update(nuove)
            spariti.extend(morti)
        esiti = await asyncio.gather(*(_manda_web(http, s, avviso) for s in web))
        spariti.extend(s.id for s, vivo in zip(web, esiti) if not vivo)

    await dimentica(db, spariti, adesso)
    log.info("notifiche ai telefoni", extra={
        "tipo": tipo, "expo": len(expo), "web": len(web), "spariti": len(spariti),
    })
    return ricevute


async def dimentica(db: AsyncSession, sessioni: list[int], prima_di: datetime) -> None:
    """Toglie le notifiche ai telefoni che non ci sono più (app disinstallata,
    permesso tolto). La sessione resta: chi riapre l'app si reiscrive da sé.

    `prima_di`: se nel frattempo si è già reiscritto, l'indirizzo è nuovo e
    non va toccato.
    """
    if not sessioni:
        return
    await db.execute(
        update(SessioneApp)
        .where(SessioneApp.id.in_(sessioni), SessioneApp.push_iscritto_il <= prima_di)
        .values(push_canale=None, push_indirizzo=None, push_chiavi=None, push_iscritto_il=None)
    )
    await db.commit()


# ── Expo ──────────────────────────────────────────────────────────────


def _intestazioni_expo() -> dict[str, str]:
    return {
        "Accept": "application/json",
        "Authorization": f"Bearer {settings.EXPO_ACCESS_TOKEN}",
    }


async def _manda_expo(
    http: httpx.AsyncClient, sessioni: list[SessioneApp], avviso: dict
) -> tuple[dict[str, int], list[int]]:
    messaggi = [{
        "to": s.push_indirizzo, "sound": "default", "priority": "high",
        "ttl": DURATA_SECONDI, **avviso,
    } for s in sessioni]
    try:
        risposta = await http.post(EXPO_INVIO, json=messaggi, headers=_intestazioni_expo())
        risposta.raise_for_status()
        biglietti = risposta.json()["data"]
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as errore:
        log.error("invio a Expo fallito", extra={"errore": _descrivi(errore)})
        return {}, []

    ricevute: dict[str, int] = {}
    spariti: list[int] = []
    # Stesso ordine dei messaggi: lo garantisce Expo.
    for sessione, biglietto in zip(sessioni, biglietti):
        if biglietto.get("status") == "ok" and biglietto.get("id"):
            ricevute[biglietto["id"]] = sessione.id
        elif _sparito(biglietto):
            spariti.append(sessione.id)
        else:
            log.error("notifica rifiutata da Expo", extra={
                "id_sessione": sessione.id, "errore": _motivo(biglietto),
            })
    return ricevute, spariti


async def controlla_ricevute(
    db: AsyncSession, ricevute: dict[str, int], inviate_il: datetime
) -> None:
    """Un «ok» di Expo vuol dire «presa in carico». Se il telefono non c'è più
    lo dice Google dopo, e si legge solo qui."""
    async with httpx.AsyncClient(timeout=10, follow_redirects=False) as http:
        try:
            risposta = await http.post(
                EXPO_RICEVUTE, json={"ids": list(ricevute)}, headers=_intestazioni_expo()
            )
            risposta.raise_for_status()
            esiti = risposta.json()["data"]
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as errore:
            log.error("ricevute di Expo non lette", extra={"errore": _descrivi(errore)})
            return
    spariti = []
    for identificativo, esito in esiti.items():
        if identificativo not in ricevute or esito.get("status") == "ok":
            continue
        if _sparito(esito):
            spariti.append(ricevute[identificativo])
        else:
            log.error("notifica non consegnata", extra={
                "id_sessione": ricevute[identificativo], "errore": _motivo(esito),
            })
    await dimentica(db, spariti, inviate_il)


def _motivo(esito: dict) -> str:
    # Il solo codice: il messaggio per esteso di Expo contiene l'indirizzo.
    return str((esito.get("details") or {}).get("error") or "sconosciuto")


def _sparito(esito: dict) -> bool:
    return _motivo(esito) == "DeviceNotRegistered"


# ── Web push ──────────────────────────────────────────────────────────


def _byte(base64url: str) -> bytes:
    return urlsafe_b64decode(base64url + "=" * (-len(base64url) % 4))


def prepara_web(sessione: SessioneApp, avviso: dict) -> tuple[bytes, dict[str, str]]:
    """Il corpo cifrato (RFC 8291) e le intestazioni firmate (RFC 8292)."""
    corpo = http_ece.encrypt(
        json.dumps(avviso).encode(),
        private_key=ec.generate_private_key(ec.SECP256R1()),
        dh=_byte(sessione.push_chiavi["p256dh"]),
        auth_secret=_byte(sessione.push_chiavi["auth"]),
        version="aes128gcm",
    )
    destinazione = urlsplit(sessione.push_indirizzo)
    firma = Vapid02.from_string(settings.VAPID_PRIVATE_KEY).sign({
        "aud": f"{destinazione.scheme}://{destinazione.netloc}",
        # A chi scrivere se qualcosa non va: il sito, o il servizio di Apple
        # rifiuta. Si può scegliere fra email e indirizzo web.
        "sub": settings.FRONTEND_URL.rstrip("/"),
    })
    return corpo, {
        **firma,
        "Content-Encoding": "aes128gcm",
        "Content-Type": "application/octet-stream",
        "TTL": str(DURATA_SECONDI),
        "Urgency": "high",
    }


async def _manda_web(http: httpx.AsyncClient, sessione: SessioneApp, avviso: dict) -> bool:
    """`False` se l'iscrizione non esiste più e va dimenticata."""
    try:
        corpo, intestazioni = prepara_web(sessione, avviso)
        risposta = await http.post(sessione.push_indirizzo, content=corpo, headers=intestazioni)
    except Exception as errore:
        # Largo di proposito: chiavi rovinate su un telefono non devono
        # fermare l'avviso agli altri.
        log.error("notifica web non inviata", extra={
            "id_sessione": sessione.id, "errore": _descrivi(errore),
        })
        return True
    if risposta.status_code in (404, 410):
        return False
    if risposta.is_error or risposta.is_redirect:
        log.error("notifica web rifiutata", extra={
            "id_sessione": sessione.id, "stato": risposta.status_code,
        })
    return True


def _descrivi(errore: Exception) -> str:
    # Il tipo e lo stato, non il testo: quello di httpx riporta l'URL, che per
    # il web push è l'indirizzo segreto del telefono.
    if isinstance(errore, httpx.HTTPStatusError):
        return f"HTTP {errore.response.status_code}"
    return type(errore).__name__
