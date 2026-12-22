"""Le rotte che servono solo all'app: accesso, sessioni, notifiche.

Per il lavoro vero (agenda, richieste, chat) l'app usa le stesse rotte del
sito. Qui c'è solo quello che un telefono ha in più di un browser.

**Chi scrive fa `commit` da sé, prima di rispondere.** Quello di `get_db`
arriva dopo che la risposta è partita: l'app potrebbe usare un token la cui
riga non c'è ancora, e un «scollegato» potrebbe non essere vero.
"""
from datetime import datetime, timezone
from typing import Annotated, List, Optional, Union

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import token_rifiutato
from app.config import settings
from app.database import get_db
from app.dependencies import get_persona_app, sessione_corrente
from app.models.client import Client, ClientAccount
from app.models.collaborator import Collaborator
from app.models.sessione_app import SessioneApp
from app.models.user import User
from app.rate_limit import limite_accesso, limiter
from app.schemas.app import (
    AccessoApp, ChiSono, IdRiga, Iscrizione, IscrizioneWeb, RinnovoApp, SessioneMia,
    StatoApp, TokenApp, Versione,
)
from app.services import sessioni_app
from app.services.accesso import riconosci
from app.services.funzioni import funzioni_di

router = APIRouter(prefix="/app", tags=["App"])

Persona = Annotated[Union[User, ClientAccount], Depends(get_persona_app)]
Db = Annotated[AsyncSession, Depends(get_db)]


def _numeri(versione: str) -> tuple[int, int, int]:
    parti = [int(p) for p in versione.split(".")]
    return tuple(parti + [0] * (3 - len(parti)))  # type: ignore[return-value]


@router.get("/status", response_model=StatoApp)
async def app_status(versione: Annotated[Optional[Versione], Query()] = None):
    """Chiamata a ogni apertura, prima dell'accesso. Non tocca il database:
    deve rispondere anche la sera in cui il resto è fermo."""
    minima = settings.APP_VERSIONE_MINIMA
    return StatoApp(
        versione_minima=minima or None,
        aggiornamento_obbligatorio=bool(
            minima and versione and _numeri(versione) < _numeri(minima)
        ),
        manutenzione=bool(settings.APP_MANUTENZIONE),
        messaggio=settings.APP_MANUTENZIONE or None,
        push_web_chiave=settings.VAPID_PUBLIC_KEY or None,
    )


async def _chi_sono(db: AsyncSession, persona: Union[User, ClientAccount]) -> ChiSono:
    staff = isinstance(persona, User)
    if staff:
        scheda = select(Collaborator.first_name, Collaborator.last_name).where(
            Collaborator.user_id == persona.id
        )
    else:
        scheda = select(Client.first_name, Client.last_name).where(
            Client.account_id == persona.id
        )
    riga = (await db.execute(scheda.limit(1))).first()
    return ChiSono(
        audience="staff" if staff else "client",
        role=persona.role.value if staff else None,
        nome=f"{riga[0]} {riga[1]}".strip() if riga else None,
        email=persona.email,
        funzioni=funzioni_di(persona),
    )


@router.post("/auth/login", response_model=TokenApp)
@limite_accesso
async def app_login(request: Request, payload: AccessoApp, db: Db):
    persona = await riconosci(db, payload.email, payload.password)
    if isinstance(persona, JSONResponse):
        return persona
    aperta = await sessioni_app.apri(
        db, persona, piattaforma=payload.piattaforma,
        dispositivo=payload.dispositivo, versione=payload.versione,
    )
    if aperta is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Credenziali non valide"
        )
    sessione, access, refresh = aperta
    risposta = TokenApp(
        access_token=access, refresh_token=refresh, scade_il=sessione.scade_il,
        persona=await _chi_sono(db, persona),
    )
    await db.commit()
    return risposta


@router.post("/auth/refresh", response_model=TokenApp)
# Largo: il salone ha un IP solo per tutti i telefoni sul Wi-Fi.
@limiter.limit("120/minute")
async def app_refresh(request: Request, payload: RinnovoApp, db: Db):
    """Token nuovi. Un rinnovo alla volta, e vanno salvati prima di usarli:
    il perché sta in `services/sessioni_app.py`."""
    esito = await sessioni_app.rinnova(db, payload.refresh_token, versione=payload.versione)
    if esito is None:
        token_rifiutato(motivo="refresh_app_non_valido")
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Sessione chiusa")
    sessione, persona, access, refresh = esito
    risposta = TokenApp(
        access_token=access, refresh_token=refresh, scade_il=sessione.scade_il,
        persona=await _chi_sono(db, persona),
    )
    await db.commit()
    return risposta


@router.post("/auth/logout", status_code=status.HTTP_204_NO_CONTENT)
async def app_logout(persona: Persona, db: Db):
    await sessioni_app.chiudi_una(db, persona, sessione_corrente.get().id, "uscita")
    await db.commit()


@router.get("/me", response_model=ChiSono)
async def app_me(persona: Persona, db: Db):
    return await _chi_sono(db, persona)


@router.get("/sessions", response_model=List[SessioneMia])
async def my_sessions(persona: Persona, db: Db):
    """I telefoni su cui sono entrata, il più usato di recente per primo."""
    questa = sessione_corrente.get().id
    uscita = []
    for sessione in await sessioni_app.elenco(db, persona):
        voce = SessioneMia.model_validate(sessione)
        voce.questa = sessione.id == questa
        uscita.append(voce)
    return uscita


@router.delete("/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
async def close_my_session(session_id: IdRiga, persona: Persona, db: Db):
    if not await sessioni_app.chiudi_una(db, persona, session_id, "chiusa_da_lontano"):
        raise HTTPException(status_code=404, detail="Sessione non trovata")
    await db.commit()


@router.put("/push", status_code=status.HTTP_204_NO_CONTENT)
async def subscribe_push(payload: Iscrizione, persona: Persona, db: Db):
    """Le notifiche di questo telefono. Si richiama a ogni apertura: il
    servizio push cambia indirizzo quando vuole, senza avvisare noi."""
    sessione = sessione_corrente.get()
    # Uno alla volta per indirizzo: due iscrizioni insieme dello stesso
    # telefono urterebbero contro il vincolo di unicità.
    await db.execute(select(func.pg_advisory_xact_lock(func.hashtext(payload.indirizzo))))
    # Chi esce e rientra ha una sessione nuova sullo stesso telefono:
    # l'indirizzo passa a lei, o gli avvisi arriverebbero doppi (o a nome di
    # chi c'era prima).
    await db.execute(
        update(SessioneApp)
        .where(SessioneApp.push_indirizzo == payload.indirizzo, SessioneApp.id != sessione.id)
        .values(push_canale=None, push_indirizzo=None, push_chiavi=None, push_iscritto_il=None)
    )
    sessione.push_canale = payload.canale
    sessione.push_indirizzo = payload.indirizzo
    sessione.push_chiavi = (
        payload.chiavi.model_dump() if isinstance(payload, IscrizioneWeb) else None
    )
    sessione.push_iscritto_il = datetime.now(timezone.utc)
    await db.commit()


@router.delete("/push", status_code=status.HTTP_204_NO_CONTENT)
async def unsubscribe_push(persona: Persona, db: Db):
    sessioni_app.togli_push(sessione_corrente.get())
    await db.commit()
