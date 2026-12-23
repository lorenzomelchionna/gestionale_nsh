import logging
from typing import Annotated, List
from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import func, or_, select
from app.audit import REGISTRAZIONE, RESET_ESEGUITO, evento
from app.database import get_db
from app.logging_config import maschera_email
from app.models.client import Client, ClientAccount, scheda_in_uso
from app.models.appointment import Appointment, appointment_detail_loads
from app.models.user import User
from app.schemas.client import (
    AdminPasswordReset, ClientCreate, ClientUpdate, ClientOut, MergePreview, MergeRequest,
    PortalAccountCreated,
)
from app.schemas.appointment import AppointmentOutWithNames
from app.schemas.common import PaginatedResponse
from app.dependencies import get_current_user, require_admin
from app.services import client_merge, portal_account, ricerca_clienti, sessioni_app
from app.services.chat import collega_conversazione, ricollega_numero
from app.utils.auth import hash_password
from app.utils.notifications import avvisi_su_whatsapp
from app.services.registro import avvisi_non_arrivati
from app.utils.modifica import applica

router = APIRouter(prefix="/clients", tags=["Clients"])

log = logging.getLogger("nsh.clienti")


def _anteprima_in_schema(a: client_merge.Anteprima) -> MergePreview:
    return MergePreview(
        source=ClientOut.model_validate(a.origine),
        target=ClientOut.model_validate(a.destinazione),
        moved=a.conteggi,
        filled_fields=a.campi_riempiti,
        notes_merged=a.note_unite,
        account_moved=a.account_spostato,
        total_rows=a.righe_totali,
    )


async def _scheda_in_schema(db: AsyncSession, client: Client) -> ClientOut:
    out = ClientOut.model_validate(client)
    if client.account_id is not None:
        accesso = (await db.execute(
            select(ClientAccount.email).where(ClientAccount.id == client.account_id)
        )).scalar_one_or_none()
        if accesso and accesso != client.email:
            out.portal_email = accesso
    return out


async def _pagina(db: AsyncSession, q, page: int, page_size: int) -> PaginatedResponse[ClientOut]:
    total = (await db.execute(select(func.count()).select_from(q.order_by(None).subquery()))).scalar_one()
    result = await db.execute(q.offset((page - 1) * page_size).limit(page_size))
    return PaginatedResponse(
        items=[ClientOut.model_validate(c) for c in result.scalars().all()],
        total=total,
        page=page,
        page_size=page_size,
        pages=-(-total // page_size),
    )


@router.get("", response_model=PaginatedResponse[ClientOut])
async def list_clients(
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=500),
    search: str = Query(""),
):
    q = select(Client).where(scheda_in_uso())
    # Always ordered: without an order, `offset` over the same query can repeat
    # or skip rows between pages, and the calendar reads all of them to pick a
    # client.
    return await _pagina(db, await ricerca_clienti.filtra(db, q, search), page, page_size)


@router.post("", response_model=ClientOut, status_code=status.HTTP_201_CREATED)
async def create_client(
    payload: ClientCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(require_admin)],
):
    client = Client(**payload.model_dump())
    db.add(client)
    await db.flush()
    # Chi ha già scritto in chat prende subito il suo nome vero lì.
    await collega_conversazione(db, client)
    await db.refresh(client)
    return ClientOut.model_validate(client)


# Prima di `/{client_id}`, che altrimenti leggerebbe «deleted» come un id.
@router.get("/deleted", response_model=PaginatedResponse[ClientOut])
async def list_deleted_clients(
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(require_admin)],
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=500),
    search: str = Query(""),
):
    """Le schede eliminate, per ripristinarle. Senza quelle unite a un'altra:
    sono vuote, e la persona è già in elenco."""
    q = select(Client).where(
        Client.is_active == False,  # noqa: E712 — confronto SQL
        or_(
            Client.notes.is_(None),
            ~Client.notes.contains(client_merge.TRACCIA_UNIONE, autoescape=True),
        ),
    )
    return await _pagina(db, await ricerca_clienti.filtra(db, q, search), page, page_size)


@router.post("/{client_id}/restore", response_model=ClientOut)
async def restore_client(
    client_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(require_admin)],
):
    """Annulla «Elimina»: la scheda torna in elenco, e se aveva un accesso al
    portale la cliente rientra con la sua password."""
    client = (await db.execute(
        select(Client).where(Client.id == client_id)
    )).scalar_one_or_none()
    if not client:
        raise HTTPException(status_code=404, detail="Cliente non trovato")
    if not client.is_active and client_merge.TRACCIA_UNIONE in (client.notes or ""):
        raise HTTPException(
            status_code=400,
            detail="Questa scheda è stata unita a un'altra: il suo storico è lì.",
        )
    client.is_active = True
    await db.flush()
    await ricollega_numero(db, client.phone)
    await db.refresh(client)
    return ClientOut.model_validate(client)


@router.get("/{client_id}", response_model=ClientOut)
async def get_client(
    client_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
):
    result = await db.execute(select(Client).where(Client.id == client_id))
    client = result.scalar_one_or_none()
    if not client:
        raise HTTPException(status_code=404, detail="Cliente non trovato")
    return await _scheda_in_schema(db, client)


@router.put("/{client_id}", response_model=ClientOut)
async def update_client(
    client_id: int,
    payload: ClientUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(require_admin)],
):
    result = await db.execute(select(Client).where(Client.id == client_id))
    client = result.scalar_one_or_none()
    if not client:
        raise HTTPException(status_code=404, detail="Cliente non trovato")
    applica(client, payload.model_dump(exclude_unset=True))
    await db.flush()
    # Il numero aggiunto dopo — «i dati mancanti si completano più tardi» — è
    # il caso tipico: la chat di quel numero deve prendere questo nome ora.
    await collega_conversazione(db, client)
    return await _scheda_in_schema(db, client)


@router.delete("/{client_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_client(
    client_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(require_admin)],
):
    result = await db.execute(select(Client).where(Client.id == client_id))
    client = result.scalar_one_or_none()
    if not client:
        raise HTTPException(status_code=404, detail="Cliente non trovato")
    client.is_active = False
    await db.flush()
    # Eliminare il doppione è uno dei due modi di sistemarlo: la chat del
    # numero passa subito alla scheda rimasta.
    await ricollega_numero(db, client.phone)


@router.get("/{client_id}/merge-preview", response_model=MergePreview)
async def preview_merge(
    client_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(require_admin)],
    source_id: int = Query(..., description="La scheda che verrà svuotata"),
):
    """Cosa comporterebbe unire `source_id` dentro `client_id`. Non tocca niente."""
    try:
        anteprima = await client_merge.prepara(db, client_id, source_id)
    except client_merge.MergeRefused as e:
        raise HTTPException(status_code=400, detail=str(e))
    return _anteprima_in_schema(anteprima)


@router.post("/{client_id}/merge", response_model=MergePreview)
async def merge_clients(
    client_id: int,
    payload: MergeRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(require_admin)],
):
    """Unisce due schede: `source_id` confluisce in `client_id`, che resta.

    `require_admin` e non `get_current_user`: sposta appuntamenti, incassi e
    buoni regalo fra due persone e non si annulla. È della stessa famiglia di
    `POST /api/admin/clients`, che è già admin — non di `GET`, che è staff.
    """
    try:
        esito = await client_merge.esegui(db, client_id, payload.source_id)
    except client_merge.MergeRefused as e:
        raise HTTPException(status_code=400, detail=str(e))

    # La chat che col doppione non sapeva quale nome prendere ora ne ha uno.
    await ricollega_numero(db, esito.destinazione.phone)

    # Il singolo passaggio di questo codice in cui i dati di una persona
    # diventano quelli di un'altra. Se un domani una cliente si ritrova
    # appuntamenti che non sono i suoi, questa riga dice quando è successo,
    # fra quali schede, e quale operatore l'ha chiesto — `attore` lo mette il
    # registro accessi.
    log.info(
        "schede cliente unite",
        extra={
            "id_destinazione": client_id,
            "id_origine": payload.source_id,
            "righe_spostate": esito.righe_totali,
            "dettaglio": esito.conteggi,
            "account_spostato": esito.account_spostato,
        },
    )
    return _anteprima_in_schema(esito)


@router.post("/{client_id}/reset-password", status_code=status.HTTP_204_NO_CONTENT)
async def reset_client_password(
    client_id: int,
    payload: AdminPasswordReset,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(require_admin)],
):
    """Admin sets a client's portal password, e.g. after they call in locked out.

    Mirrors `POST /api/admin/team/{user_id}/reset-password` for staff. Before
    this there was no way in for a client who lost access to their own inbox:
    the only path was the self-service `forgot-password` email, which is no
    help if the email itself is unreachable.
    """
    result = await db.execute(select(Client).where(Client.id == client_id))
    client = result.scalar_one_or_none()
    if not client:
        raise HTTPException(status_code=404, detail="Cliente non trovato")
    if not client.account_id:
        raise HTTPException(
            status_code=400, detail="Questo cliente non ha un account sul portale"
        )

    account = (await db.execute(
        select(ClientAccount).where(ClientAccount.id == client.account_id)
    )).scalar_one_or_none()
    if not account:
        raise HTTPException(status_code=404, detail="Account portale non trovato")

    # Su un account non verificato il login rifiuta comunque, password giusta o
    # no. Senza questo controllo l'operatore detterebbe una password che non
    # funziona e non saprebbe perché: la strada per quel caso è rimandare il
    # codice, non cambiare la password. Verificare l'indirizzo da qui non è
    # un'opzione — è la prova che l'indirizzo è suo, e da quella prova dipende
    # l'aggancio alla scheda del salone.
    if not account.email_verified:
        raise HTTPException(
            status_code=400,
            detail="Indirizzo email non ancora verificato: la cliente deve prima "
                   "inserire il codice ricevuto per posta. Cambiare la password "
                   "non la farebbe entrare.",
        )

    account.password_hash = await hash_password(payload.new_password)
    # I link «password dimenticata» già spediti smettono di valere da soli: la
    # firma contiene la password di prima (`services/reset_password.py`).
    await sessioni_app.chiudi_tutte(db, account, "password_cambiata")
    await db.commit()  # prima di rispondere: i telefoni devono essere già fuori

    # `via` distingue questo reset da quello self-service, che scrive lo stesso
    # nome di evento: chi guarda il registro deve poter dire se la password
    # l'ha cambiata la cliente col token via email o un operatore dal
    # gestionale. Chi sia l'operatore lo mette già `attore`.
    evento(
        RESET_ESEGUITO,
        id_account=account.id,
        email=maschera_email(account.email),
        via="admin",
    )


@router.post(
    "/{client_id}/portal-account",
    response_model=PortalAccountCreated,
    status_code=status.HTTP_201_CREATED,
)
async def create_portal_account(
    client_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(require_admin)],
):
    """Crea l'accesso al portale per una cliente iscritta al banco.

    `require_admin` come il reset e la fusione: crea una credenziale valida
    per l'account di un'altra persona, che è un'altra cosa dal consultarne la
    scheda.

    La password in chiaro esce **solo qui**, in risposta alla chiamata che
    l'ha generata. Non viene scritta da nessuna parte: a database ne resta
    l'hash, nel registro nemmeno quello. Se l'operatore la perde prima di
    darla alla cliente, si usa «Password portale» per rigenerarla.
    """
    try:
        esito = await portal_account.crea(db, client_id)
    except LookupError:
        raise HTTPException(status_code=404, detail="Cliente non trovato")
    except portal_account.PortalAccountRefused as e:
        raise HTTPException(status_code=400, detail=str(e))

    client = (await db.execute(select(Client).where(Client.id == client_id))).scalar_one()

    # Stesso nome di evento della registrazione dal portale, con `tipo` a
    # distinguerle: chi cerca «quando è nato questo account» trova una riga
    # sola da cercare, non due a seconda di chi l'ha creato.
    evento(
        REGISTRAZIONE,
        id_account=esito.account.id,
        email=maschera_email(esito.account.email),
        tipo="creato_da_admin",
    )

    return PortalAccountCreated(
        client=ClientOut.model_validate(client),
        email=esito.account.email,
        temp_password=esito.password_temporanea,
    )


@router.get("/{client_id}/appointments", response_model=List[AppointmentOutWithNames])
async def get_client_appointments(
    client_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
):
    result = await db.execute(
        select(Appointment)
        .options(*appointment_detail_loads())
        .where(Appointment.client_id == client_id)
        .order_by(Appointment.start_time.desc())
    )
    appointments = result.scalars().all()
    whatsapp = await avvisi_su_whatsapp(db)
    mancati = await avvisi_non_arrivati(db, [a.id for a in appointments])
    return [AppointmentOutWithNames.from_appointment(a, whatsapp, mancati.get(a.id)) for a in appointments]
