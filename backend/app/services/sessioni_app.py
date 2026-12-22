"""Aprire, rinnovare e chiudere le sessioni dell'app.

Due token, come sul sito, ma solo quello corto è firmato:

- **access**: un JWT da mezz'ora, uguale a quelli del sito più due campi,
  `sid` (la riga) e `giro` (quante volte è stata rinnovata). Chi ha `sid`
  viene controllato in tabella a ogni richiesta: chiudere la sessione ha
  effetto subito, non alla scadenza. I token del sito non hanno `sid`: si
  chiudono tutti insieme (`services/sessioni_sito.py`).
- **refresh**: `<id riga>.<giro>.<32 byte casuali>.<firma>`. Non è un JWT,
  quindi non si può scambiare sulle rotte di rinnovo del sito, e in tabella c'è
  solo l'impronta. A farlo valere è l'impronta; la firma serve a riconoscere un
  token **nostro ma vecchio** da uno inventato.

**Il rinnovo cambia il refresh ogni volta**, e con un telefono ha un problema:
la risposta può perdersi per strada (galleria, ascensore). L'app ritenterebbe
col token vecchio e resterebbe fuori per colpa della rete. Perciò il vecchio
resta buono finché non arriva una richiesta fatta col token nuovo, che è la
prova che la risposta è arrivata. Dopo, il vecchio è bruciato: se ricompare —
quello o uno qualsiasi dei precedenti — due persone hanno in mano la stessa
sessione, non si sa quale sia quella giusta, e si chiude.

All'app restano due obblighi: un rinnovo alla volta, e salvare i token nuovi
**prima** di usarli.
"""
import hashlib
import hmac
import logging
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional, Union

from sqlalchemy import delete, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import set_committed_value

from app.audit import evento
from app.config import settings
from app.models.client import ClientAccount, scheda_eliminata
from app.models.sessione_app import SessioneApp
from app.models.user import User
from app.utils.auth import create_access_token

# Ripartono a ogni rinnovo: chi apre l'app ogni giorno non rifà mai l'accesso.
# Nel browser (la versione per iPhone) non c'è il portachiavi del telefono, e
# la sessione è più facile da rubare: dura meno.
DURATA = {
    "android": timedelta(days=90),
    "ios": timedelta(days=90),
    "web": timedelta(days=30),
}

#: Oltre, si chiude la meno usata. Nessuno ha venti telefoni: è un argine a
#: chi entra in ciclo, non una regola per le persone.
MASSIMO_PER_ACCOUNT = 20

#: Le righe chiuse o scadute restano un mese, per capire cos'è successo.
CONSERVAZIONE = timedelta(days=30)

SESSIONE_APERTA = "sessione_app_aperta"
SESSIONE_CHIUSA = "sessione_app_chiusa"
REFRESH_RIUSATO = "sessione_app_refresh_riusato"

Soggetto = Union[User, ClientAccount]


def _impronta(segreto: str) -> str:
    return hashlib.sha256(segreto.encode()).hexdigest()


def _firma(corpo: str) -> str:
    return hmac.new(
        settings.SECRET_KEY.encode(), f"refresh-app:{corpo}".encode(), hashlib.sha256
    ).hexdigest()[:32]


def _refresh(sessione: SessioneApp, segreto: str) -> str:
    corpo = f"{sessione.id}.{sessione.giro}.{segreto}"
    return f"{corpo}.{_firma(corpo)}"


def _adesso() -> datetime:
    return datetime.now(timezone.utc)


def _di(soggetto: Soggetto):
    """La condizione SQL «sessioni di questa persona»."""
    if isinstance(soggetto, User):
        return SessioneApp.user_id == soggetto.id
    return SessioneApp.client_account_id == soggetto.id


def _aperta():
    return (SessioneApp.chiusa_il.is_(None)) & (SessioneApp.scade_il > _adesso())


def _access(sessione: SessioneApp, soggetto: Soggetto) -> str:
    # `type: client` è il confine fra clienti e staff (vedi `dependencies.py`):
    # va messo qui esattamente come nel login del sito.
    extra = {"role": soggetto.role} if isinstance(soggetto, User) else {"type": "client"}
    return create_access_token(
        soggetto.id, {**extra, "sid": sessione.id, "giro": sessione.giro}
    )


async def apri(
    db: AsyncSession,
    soggetto: Soggetto,
    *,
    piattaforma: str,
    dispositivo: Optional[str] = None,
    versione: Optional[str] = None,
) -> Optional[tuple[SessioneApp, str, str]]:
    """Una sessione nuova: (riga, access, refresh).

    `None` se nel frattempo la password è cambiata. Il controllo della
    password e questa riga non sono lo stesso istante: un accesso fatto con
    quella vecchia, finito subito dopo il cambio, lascerebbe dentro proprio
    chi si voleva fuori. Bloccando la riga della persona, o si arriva prima
    (e la chiusura vede questa sessione) o dopo (e l'hash è un altro).
    """
    tabella = type(soggetto)
    adesso_in_tabella = (await db.execute(
        select(tabella.password_hash, tabella.is_active)
        .where(tabella.id == soggetto.id).with_for_update(key_share=True)
    )).first()
    if adesso_in_tabella is None or tuple(adesso_in_tabella) != (soggetto.password_hash, True):
        return None

    aperte = (await db.execute(
        select(SessioneApp).where(_di(soggetto), _aperta())
        .order_by(SessioneApp.ultimo_uso.desc(), SessioneApp.id.desc())
    )).scalars().all()
    for vecchia in aperte[MASSIMO_PER_ACCOUNT - 1:]:
        chiudi(vecchia, "troppe_sessioni")

    segreto = secrets.token_urlsafe(32)
    adesso = _adesso()
    sessione = SessioneApp(
        user_id=soggetto.id if isinstance(soggetto, User) else None,
        client_account_id=None if isinstance(soggetto, User) else soggetto.id,
        refresh_hash=_impronta(segreto),
        precedente_valido=False,
        giro=1,
        piattaforma=piattaforma,
        dispositivo=dispositivo,
        versione_app=versione,
        creata_il=adesso,
        ultimo_uso=adesso,
        scade_il=adesso + DURATA[piattaforma],
    )
    db.add(sessione)
    await db.flush()
    evento(SESSIONE_APERTA, id_sessione=sessione.id, piattaforma=piattaforma)
    return sessione, _access(sessione, soggetto), _refresh(sessione, segreto)


async def rinnova(
    db: AsyncSession, refresh: str, *, versione: Optional[str] = None
) -> Optional[tuple[SessioneApp, Soggetto, str, str]]:
    """Token nuovi al posto di questo refresh, o `None` se non vale."""
    # `[0-9]` e non `\d`, che accetta cifre che non lo sono per `int`; al più
    # nove, perché l'id è un intero a 32 bit.
    parti = re.fullmatch(r"(([0-9]{1,9})\.[0-9]{1,9}\.([A-Za-z0-9_-]{43}))\.([0-9a-f]{32})", refresh)
    if parti is None:
        return None
    corpo, identificativo, segreto, firma = parti.groups()

    # `FOR UPDATE`: due rinnovi insieme leggerebbero la stessa riga e uno dei
    # due telefoni resterebbe con un token che non esiste più.
    sessione = (await db.execute(
        select(SessioneApp).where(SessioneApp.id == int(identificativo)).with_for_update()
    )).scalar_one_or_none()
    if sessione is None or sessione.chiusa_il is not None or sessione.scade_il <= _adesso():
        return None

    impronta = _impronta(segreto)
    attuale = hmac.compare_digest(impronta, sessione.refresh_hash)
    # La risposta di prima si è persa: si riparte dallo stesso token.
    risposta_persa = sessione.precedente_valido and hmac.compare_digest(
        impronta, sessione.refresh_precedente_hash or ""
    )
    if not (attuale or risposta_persa):
        # Un token inventato non chiude niente: l'id è un numero in fila, e
        # basterebbe mandarne a caso per buttare fuori gli altri. La firma
        # dice che questo invece l'avevamo dato noi.
        if hmac.compare_digest(firma, _firma(corpo)):
            evento(REFRESH_RIUSATO, logging.WARNING, id_sessione=sessione.id)
            chiudi(sessione, "refresh_riusato")
            # Commit qui: chi chiama risponde 401 con un'eccezione, e
            # `get_db` annullerebbe la chiusura.
            await db.commit()
        return None

    if sessione.user_id is not None:
        soggetto: Optional[Soggetto] = await db.get(User, sessione.user_id)
    else:
        soggetto = await db.get(ClientAccount, sessione.client_account_id)
    if soggetto is None or not soggetto.is_active:
        return None
    if isinstance(soggetto, ClientAccount) and await scheda_eliminata(db, soggetto):
        return None

    nuovo = secrets.token_urlsafe(32)
    adesso = _adesso()
    sessione.refresh_precedente_hash = impronta
    sessione.precedente_valido = True
    sessione.refresh_hash = _impronta(nuovo)
    sessione.giro += 1
    sessione.ultimo_uso = adesso
    sessione.scade_il = adesso + DURATA[sessione.piattaforma]
    if versione:
        sessione.versione_app = versione
    await db.flush()
    return sessione, soggetto, _access(sessione, soggetto), _refresh(sessione, nuovo)


async def verifica(db: AsyncSession, payload: dict, soggetto: Soggetto) -> Optional[SessioneApp]:
    """La sessione di un access token dell'app, se è ancora aperta."""
    sessione = (await db.execute(
        select(SessioneApp).where(SessioneApp.id == payload["sid"], _di(soggetto), _aperta())
    )).scalar_one_or_none()
    if sessione is None:
        return None
    if sessione.precedente_valido and payload.get("giro") == sessione.giro:
        # L'app sta usando il token nuovo, quindi la risposta le è arrivata:
        # quello vecchio non serve più. Commit subito, per non tenere bloccata
        # la riga per tutta la richiesta — l'app ne manda diverse insieme.
        await db.execute(
            update(SessioneApp)
            .where(SessioneApp.id == sessione.id, SessioneApp.giro == payload["giro"])
            .values(precedente_valido=False)
        )
        await db.commit()
    return sessione


def chiudi(sessione: SessioneApp, motivo: str) -> None:
    if sessione.chiusa_il is not None:
        return
    sessione.chiusa_il = _adesso()
    sessione.motivo_chiusura = motivo
    togli_push(sessione)
    evento(SESSIONE_CHIUSA, id_sessione=sessione.id, motivo=motivo)


def togli_push(sessione: SessioneApp) -> None:
    sessione.push_canale = None
    sessione.push_indirizzo = None
    sessione.push_chiavi = None
    sessione.push_iscritto_il = None


async def elenco(db: AsyncSession, soggetto: Soggetto) -> list[SessioneApp]:
    return list((await db.execute(
        select(SessioneApp).where(_di(soggetto), _aperta())
        .order_by(SessioneApp.ultimo_uso.desc(), SessioneApp.id.desc())
    )).scalars().all())


async def chiudi_una(
    db: AsyncSession, soggetto: Soggetto, id_sessione: int, motivo: str
) -> bool:
    """Chiude una sessione di questa persona. `False` se non è sua o non c'è."""
    sessione = (await db.execute(
        select(SessioneApp).where(SessioneApp.id == id_sessione, _di(soggetto), _aperta())
    )).scalar_one_or_none()
    if sessione is None:
        return False
    chiudi(sessione, motivo)
    await db.flush()
    return True


async def chiudi_tutte(
    db: AsyncSession, soggetto: Soggetto, motivo: str, *, tranne: Optional[int] = None
) -> int:
    """Password cambiata o account spento: fuori tutti, telefoni e browser.

    È quello che ci si aspetta cambiando password dopo aver perso il telefono
    o lasciato aperto un computer. Dal sito si esce tutti insieme, compreso
    chi sta chiedendo il cambio: deve ricevere token nuovi.
    """
    tabella = type(soggetto)
    # La somma la fa il database: due cambi insieme letti da qui darebbero lo
    # stesso numero, e i token emessi in mezzo resterebbero buoni.
    versione = (await db.execute(
        update(tabella).where(tabella.id == soggetto.id)
        .values(versione_sessioni=tabella.versione_sessioni + 1)
        .returning(tabella.versione_sessioni)
        .execution_options(synchronize_session=False)
    )).scalar_one()
    set_committed_value(soggetto, "versione_sessioni", versione)
    chiuse = 0
    for sessione in await elenco(db, soggetto):
        if sessione.id != tranne:
            chiudi(sessione, motivo)
            chiuse += 1
    await db.flush()
    return chiuse


async def pulisci(db: AsyncSession) -> int:
    """Via le righe chiuse o scadute da più di un mese."""
    limite = _adesso() - CONSERVAZIONE
    esito = await db.execute(delete(SessioneApp).where(
        or_(SessioneApp.chiusa_il < limite, SessioneApp.scade_il < limite)
    ))
    return esito.rowcount or 0
