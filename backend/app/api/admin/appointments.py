import logging
from typing import Annotated, List, Optional
from datetime import date, datetime, timedelta, timezone
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status, Query
from fastapi.responses import JSONResponse, Response
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, and_, or_
from app.database import get_db
from app.models.appointment import (
    Appointment, AppointmentService, AppointmentStatus, AppointmentOrigin,
    appointment_detail_loads,
)
from app.models.service import Service
from app.models.client import Client
from app.models.collaborator import Collaborator
from app.models.booking_config import BookingConfig
from app.models.user import User, UserRole
from app.schemas.appointment import (
    AppointmentCheckout, AppointmentComplete, AppointmentCreate, AppointmentUpdate,
    AppointmentOut, AppointmentOutWithNames, AppointmentReject, AppointmentReschedule,
    coperto_da_buoni,
)
from app.models.payment import Payment, PaymentMethod, PaymentType, incassi_validi
from app.services.vendite import collega, scala_venduti
from app.services import lista_attesa, modifiche, operazioni
from app.services.operazioni import CodiceOperazione
from app.schemas.common import PaginatedResponse
from app.dependencies import get_current_user, require_admin
from app.utils.notifications import avvisi_su_whatsapp
from app.utils.tempo import istante, istante_da_ingresso, oggi_salone, ora_salone
from app.services.availability import blocca_agenda, salone_chiuso, sovrapposti
from app.services.registro import avvisi_non_arrivati
from app.services.esporta import ESCLUSI, foglio_appuntamenti
from app.audit import CHIUSURA_FORZATA, ESPORTAZIONE, evento
from app.utils.modifica import applica
from datetime import time as ora_del_giorno

log = logging.getLogger("nsh.notifiche")

router = APIRouter(prefix="/appointments", tags=["Appointments"])


def _trigger_booking_confirmation(appointment_id: int):
    """Fire-and-forget dual-channel (email + WA) confirmation."""
    try:
        from app.tasks.reminders import send_booking_confirmation_task
        send_booking_confirmation_task.delay(appointment_id)
    except Exception:
        log.exception("conferma non accodata", extra={"id_appuntamento": appointment_id})


def _avvisa_cliente(appointment_id: int, tipo: str, fra: int = 0) -> None:
    """Accoda l'avviso alla cliente. Dopo il `commit`, come per la conferma."""
    try:
        from app.tasks.reminders import avvisa_cliente
        avvisa_cliente.apply_async(args=[appointment_id, tipo], countdown=fra or None)
    except Exception:
        log.exception(
            "avviso alla cliente non accodato", extra={"id_appuntamento": appointment_id, "tipo": tipo},
        )


async def _load_appointment(
    db: AsyncSession, appointment_id: int, blocca: bool = False,
) -> Appointment:
    """`blocca`: per chi sta per cambiarlo, prima di guardarne lo stato."""
    if blocca:
        await modifiche.blocca(db, appointment_id)
    result = await db.execute(
        select(Appointment)
        .options(*appointment_detail_loads())
        .where(Appointment.id == appointment_id)
        # Dopo una scrittura la risposta deve dire com'è adesso, non com'era
        # in memoria.
        .execution_options(populate_existing=True)
    )
    a = result.scalar_one_or_none()
    if not a:
        raise HTTPException(status_code=404, detail="Appuntamento non trovato")
    return a


async def _arricchisci(db: AsyncSession, appuntamenti) -> List[AppointmentOutWithNames]:
    whatsapp = await avvisi_su_whatsapp(db)
    mancati = await avvisi_non_arrivati(db, [a.id for a in appuntamenti])
    return [AppointmentOutWithNames.from_appointment(a, whatsapp, mancati.get(a.id)) for a in appuntamenti]


async def _risposta(db: AsyncSession, a: Appointment) -> AppointmentOutWithNames:
    return (await _arricchisci(db, [a]))[0]


@router.get("", response_model=PaginatedResponse[AppointmentOutWithNames])
async def list_appointments(
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    date_from: Optional[datetime] = Query(None),
    date_to: Optional[datetime] = Query(None),
    collaborator_id: Optional[int] = Query(None),
    client_id: Optional[int] = Query(None),
    status_filter: Optional[str] = Query(None, alias="status"),
    search: Optional[str] = Query(None, min_length=2, max_length=100),
    order: str = Query("asc", pattern="^(asc|desc)$"),
):
    """L'elenco degli appuntamenti, con i filtri per trovarne uno.

    L'ordine è un parametro e non una costante perché le due schermate che
    leggono da qui vogliono il contrario l'una dell'altra: il calendario legge
    una giornata dall'inizio alla fine, l'elenco storico parte da ieri e va
    all'indietro. Il default resta `asc`, che è quello che il calendario si
    aspettava già prima che questo parametro esistesse.
    """
    q = select(Appointment).options(*appointment_detail_loads())
    # `istante_da_ingresso` e non il valore grezzo: `date_from`/`date_to`
    # arrivano dal browser come cifre di orologio senza fuso — mezzanotte a
    # Roma — e letti così com'sono contro `start_time` (un istante) venivano
    # interpretati nel fuso del *processo*. Su Railway, dove il processo non
    # ha `TZ` e gira quindi in UTC, un filtro per una giornata finiva
    # spostato di un'ora o due rispetto a quella che l'utente intendeva.
    if date_from:
        q = q.where(Appointment.start_time >= istante_da_ingresso(date_from))
    if date_to:
        q = q.where(Appointment.start_time <= istante_da_ingresso(date_to))
    if collaborator_id:
        q = q.where(Appointment.collaborator_id == collaborator_id)
    if client_id:
        q = q.where(Appointment.client_id == client_id)
    if status_filter:
        # Non un enum nella firma: per le app installate sarebbe una
        # restrizione del contratto.
        try:
            q = q.where(Appointment.status == AppointmentStatus(status_filter))
        except ValueError:
            raise HTTPException(status_code=400, detail="Stato sconosciuto")
    if search:
        # Nome, cognome o telefono: al banco si cerca con quello che si ha in
        # mano, che è una delle tre cose e non si sa mai quale.
        like = f"%{search.strip()}%"
        q = q.join(Appointment.client).where(or_(
            Client.first_name.ilike(like),
            Client.last_name.ilike(like),
            Client.phone.ilike(like),
            (Client.first_name + " " + Client.last_name).ilike(like),
        ))

    total = (await db.execute(select(func.count()).select_from(q.subquery()))).scalar_one()
    ordering = (
        Appointment.start_time.desc() if order == "desc" else Appointment.start_time.asc()
    )
    result = await db.execute(q.order_by(ordering, Appointment.id).offset((page - 1) * page_size).limit(page_size))
    return PaginatedResponse(
        items=await _arricchisci(db, result.scalars().all()),
        total=total, page=page, page_size=page_size, pages=-(-total // page_size),
    )


@router.get("/pending", response_model=List[AppointmentOutWithNames])
async def list_pending(
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
):
    result = await db.execute(
        select(Appointment)
        .options(*appointment_detail_loads())
        .where(Appointment.status == AppointmentStatus.pending)
        .order_by(Appointment.created_at)
    )
    return await _arricchisci(db, result.scalars().all())


#: Più di un anno in un file non serve a niente in salone e pesa sul server.
MAX_GIORNI_EXPORT = 366
MIME_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@router.get("/export")
async def export_appointments(
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(require_admin)],
    dal: Optional[date] = Query(None, description="Primo giorno (incluso); default oggi"),
    al: Optional[date] = Query(None, description="Ultimo giorno (incluso); default fra 30 giorni"),
):
    """Gli appuntamenti fra due giorni, in un file Excel.

    Solo amministratori: il file contiene nomi e telefoni di tutte le
    clienti del periodo, ed è l'unico punto del gestionale da cui escono
    tutti insieme. Ogni esportazione finisce nel registro di sicurezza.
    Dichiarata prima di `/{appointment_id}`, che altrimenti la catturerebbe.
    """
    dal = dal or oggi_salone()
    al = al or dal + timedelta(days=30)
    if al < dal:
        raise HTTPException(status_code=422, detail="La data finale è prima di quella iniziale.")
    if (al - dal).days >= MAX_GIORNI_EXPORT:
        raise HTTPException(status_code=422, detail="Si può esportare al massimo un anno alla volta.")

    result = await db.execute(
        select(Appointment)
        .options(*appointment_detail_loads())
        .where(
            Appointment.start_time >= istante(dal, ora_del_giorno(0, 0)),
            Appointment.start_time < istante(al + timedelta(days=1), ora_del_giorno(0, 0)),
            Appointment.status.notin_(ESCLUSI),
        )
        .order_by(Appointment.start_time, Appointment.collaborator_id, Appointment.id)
    )
    appuntamenti = result.scalars().all()
    contenuto = foglio_appuntamenti(appuntamenti, dal, al)

    evento(ESPORTAZIONE, dal=dal.isoformat(), al=al.isoformat(), righe=len(appuntamenti))
    nome = f"appuntamenti_{dal.isoformat()}_{al.isoformat()}.xlsx"
    return Response(
        content=contenuto,
        media_type=MIME_XLSX,
        headers={
            "Content-Disposition": f'attachment; filename="{nome}"',
            "Cache-Control": "no-store",
        },
    )


# Query, non campo del corpo: è una decisione su questa richiesta, non un
# dato dell'appuntamento.
ForzaChiusura = Annotated[bool, Query(
    description="Solo admin: prenota anche se il salone è chiuso quel giorno",
)]


async def _controlla_chiusura(
    db: AsyncSession, inizio: datetime, utente: User, forza: bool,
) -> None:
    """Rifiuta un appuntamento in un giorno di chiusura del salone.

    Fino al 2026-12-10 lo controllava solo la finestra «Nuovo appuntamento»,
    e con un «Sì, crea comunque» che valeva per chiunque: un collaboratore,
    una pagina rimasta aperta con un bundle vecchio o una chiamata diretta
    prenotavano a salone chiuso. Ora decide il server.

    Un admin può forzare (un'apertura straordinaria decisa all'ultimo), e la
    forzatura resta nel registro di sicurezza. Un collaboratore no: chiude il
    salone chi ne gestisce le impostazioni.

    Conta solo `closed_dates`, come nel calcolo della disponibilità: i giorni
    della settimana li decidono gli orari dei collaboratori e i giorni
    straordinari, che possono aprire anche un lunedì.
    """
    giorno = ora_salone(istante_da_ingresso(inizio)).date()
    cfg = (await db.execute(select(BookingConfig).limit(1))).scalar_one_or_none()
    if not salone_chiuso(cfg, giorno):
        return
    if forza and utente.role == UserRole.admin:
        evento(CHIUSURA_FORZATA, giorno=giorno.isoformat())
        return
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail=(
            f"Il salone è chiuso il {giorno:%d/%m/%Y}."
            + (" Solo un admin può prenotare in un giorno di chiusura."
               if utente.role != UserRole.admin else "")
        ),
    )


# Lo chiede chi chiama, e non è il comportamento di sempre: le app già
# installate avvisano da sole e contano sul fatto che il server non rifiuti.
ControllaSovrapposizioni = Annotated[bool, Query(
    description="Rifiuta con 409 (`motivo`: `sovrapposizione`) se la persona è già "
                "impegnata a quell'ora; senza, l'appuntamento si salva comunque",
)]


async def _sovrapposizione(
    db: AsyncSession, collaborator_id: int, inizio: datetime, fine: datetime,
    servizi: List[Service], escludi: List[int], controlla: bool,
) -> Optional[JSONResponse]:
    """Mette in fila chi tocca la stessa agenda e, se chiesto, dice con chi si
    accavalla.

    Il salone può incastrare due clienti di proposito, quindi non è un divieto:
    chi riceve il 409 rimanda la richiesta senza il controllo. Il blocco invece
    si prende sempre, altrimenti una prenotazione dal portale nello stesso
    istante non vedrebbe questo appuntamento.

    `motivo` accanto a `detail` distingue questo 409 da quello del salone
    chiuso, che si forza in un altro modo.
    """
    inizio, fine = istante_da_ingresso(inizio), istante_da_ingresso(fine)
    await blocca_agenda(db, collaborator_id, ora_salone(inizio).date())
    if not controlla:
        return None
    altri = await sovrapposti(db, collaborator_id, inizio, fine, servizi, escludi)
    if not altri:
        return None
    chi = await db.get(Collaborator, collaborator_id)
    elenco = ", ".join(
        f"{a.client.first_name} {a.client.last_name} "
        f"({ora_salone(a.start_time):%H:%M}–{ora_salone(a.end_time):%H:%M})"
        for a in altri
    )
    return JSONResponse(
        status_code=status.HTTP_409_CONFLICT,
        content={"detail": f"{chi.first_name} ha già {elenco}.", "motivo": "sovrapposizione"},
    )


def _in_ordine(inizio: datetime, fine: datetime) -> tuple[datetime, datetime]:
    """Gli istanti da salvare. Un appuntamento che finisce prima di cominciare
    non occupa nessuno slot, e il portale venderebbe la stessa ora."""
    inizio, fine = istante_da_ingresso(inizio), istante_da_ingresso(fine)
    if fine <= inizio:
        raise HTTPException(status_code=400, detail="L'ora di fine deve essere dopo quella di inizio")
    return inizio, fine


async def _servizi(db: AsyncSession, ids: List[int]) -> List[Service]:
    trovati = {
        s.id: s for s in (await db.execute(select(Service).where(Service.id.in_(ids)))).scalars()
    }
    for sid in ids:
        if sid not in trovati:
            raise HTTPException(status_code=400, detail=f"Servizio {sid} non trovato")
    return [trovati[sid] for sid in ids]


async def _collaboratore(db: AsyncSession, collaborator_id: int) -> None:
    if await db.get(Collaborator, collaborator_id) is None:
        raise HTTPException(status_code=400, detail="Collaboratore non trovato")


@router.post("", response_model=AppointmentOutWithNames, status_code=status.HTTP_201_CREATED)
async def create_appointment(
    payload: AppointmentCreate,
    dopo: BackgroundTasks,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    forza_chiusura: ForzaChiusura = False,
    controlla_sovrapposizioni: ControllaSovrapposizioni = False,
    codice: CodiceOperazione = None,
):
    fatto = await operazioni.gia_fatta(db, codice, current_user.id, "appuntamento")
    if fatto is not None:
        return await _risposta(db, await _load_appointment(db, fatto))
    inizio, fine = _in_ordine(payload.start_time, payload.end_time)
    if await db.get(Client, payload.client_id) is None:
        raise HTTPException(status_code=400, detail="Cliente non trovata")
    await _collaboratore(db, payload.collaborator_id)
    services = await _servizi(db, payload.service_ids)
    await _controlla_chiusura(db, inizio, current_user, forza_chiusura)

    conflitto = await _sovrapposizione(
        db, payload.collaborator_id, inizio, fine,
        services, [], controlla_sovrapposizioni,
    )
    if conflitto is not None:
        # Non è un errore per chi gestisce la transazione, ma il codice non va
        # tenuto: chi insiste lo rimanda.
        await db.rollback()
        return conflitto

    appt = Appointment(
        client_id=payload.client_id,
        collaborator_id=payload.collaborator_id,
        start_time=inizio,
        end_time=fine,
        notes=payload.notes,
        status=AppointmentStatus.confirmed,
        origin=payload.origin,
    )
    db.add(appt)
    await db.flush()

    for svc in services:
        db.add(AppointmentService(
            appointment_id=appt.id,
            service_id=svc.id,
            price_snapshot=float(svc.price),
        ))
    # Committed before the hand-off, not after: the worker reads the
    # appointment from its own transaction, so an id queued while this one is
    # still open points at a row it cannot see — and the client's confirmation
    # is dropped in silence.
    await lista_attesa.soddisfa(db, appt.client_id, payload.service_ids)
    await operazioni.ricorda(db, codice, appt.id)
    await db.commit()
    dopo.add_task(_trigger_booking_confirmation, appt.id)

    return await _risposta(db, await _load_appointment(db, appt.id))


@router.get("/{appointment_id}", response_model=AppointmentOutWithNames)
async def get_appointment(
    appointment_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
):
    return await _risposta(db, await _load_appointment(db, appointment_id))


@router.put("/{appointment_id}", response_model=AppointmentOutWithNames)
async def update_appointment(
    appointment_id: int,
    payload: AppointmentUpdate,
    dopo: BackgroundTasks,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    forza_chiusura: ForzaChiusura = False,
    controlla_sovrapposizioni: ControllaSovrapposizioni = False,
):
    # La riga prima dell'agenda, come fa la cliente che chiede una modifica:
    # presi in ordine opposto, i due blocchi si aspetterebbero a vicenda.
    a = await _load_appointment(db, appointment_id, blocca=True)
    dati = payload.model_dump(exclude_unset=True, exclude={"service_ids"})
    for campo in ("start_time", "end_time"):
        if dati.get(campo) is not None:
            dati[campo] = istante_da_ingresso(dati[campo])
    # Le note si scrivono anche dopo; quando, con chi e cosa no. Una visita
    # chiusa è già stata pagata su quei servizi, e una annullata è stata detta
    # alla cliente così com'era.
    if a.status in modifiche.FINITI and (
        payload.service_ids is not None
        or any(
            dati.get(c) is not None and dati[c] != getattr(a, c)
            for c in ("start_time", "end_time", "collaborator_id")
        )
    ):
        raise HTTPException(
            status_code=400, detail="L'appuntamento è già chiuso: si possono cambiare solo le note",
        )
    if dati.get("collaborator_id") is not None and dati["collaborator_id"] != a.collaborator_id:
        await _collaboratore(db, dati["collaborator_id"])
    nuovi_servizi = None
    if payload.service_ids is not None:
        if not payload.service_ids:
            raise HTTPException(status_code=400, detail="Scegli almeno un servizio")
        nuovi_servizi = await _servizi(db, payload.service_ids)
    # Solo se cambia giorno: correggere le note di un appuntamento già preso
    # in un giorno poi chiuso non deve diventare impossibile.
    if dati.get("start_time") is not None:
        nuovo = ora_salone(istante_da_ingresso(dati["start_time"])).date()
        if nuovo != ora_salone(a.start_time).date():
            await _controlla_chiusura(db, dati["start_time"], current_user, forza_chiusura)
    chi = dati.get("collaborator_id") or a.collaborator_id
    inizio, fine = dati.get("start_time") or a.start_time, dati.get("end_time") or a.end_time
    if (inizio, fine) != (a.start_time, a.end_time):
        _in_ordine(inizio, fine)
    # Restando dentro il proprio posto («Termina prima», una nota) non si può
    # finire addosso a nessuno che non ci fosse già.
    if chi != a.collaborator_id or inizio < a.start_time or fine > a.end_time:
        conflitto = await _sovrapposizione(
            db, chi, inizio, fine,
            nuovi_servizi if nuovi_servizi is not None
            else [s.service for s in a.appointment_services if s.service is not None],
            # Una modifica chiesta dalla cliente non si scontra con
            # l'appuntamento che sostituirà.
            [i for i in (a.id, a.replaces_appointment_id) if i is not None],
            controlla_sovrapposizioni,
        )
        if conflitto is not None:
            return conflitto
    # Se l'orario cambia, il promemoria già mandato era per l'orario vecchio:
    # senza questo, `reminder_sent` restava `True` e per il nuovo orario non
    # ne sarebbe partito uno nuovo — silenzioso, perché la modifica va comunque
    # a buon fine.
    if "start_time" in dati and dati["start_time"] != a.start_time:
        a.reminder_sent = False
        a.whatsapp_reminder_sent = False
    inizio_prima = a.start_time
    applica(a, dati)
    # La cliente aveva una conferma con un altro orario. Non per le richieste in
    # attesa, che avranno la loro conferma, né per chi cambia solo la durata.
    spostato = (
        a.status == AppointmentStatus.confirmed
        and dati.get("start_time") is not None
        and dati["start_time"] != inizio_prima
    )
    if spostato and a.spostato_da is None:
        a.spostato_da = inizio_prima

    if nuovi_servizi is not None:
        # I servizi che c'erano già tengono il prezzo concordato.
        concordati: dict[int, list[float]] = {}
        for s in a.appointment_services:
            concordati.setdefault(s.service_id, []).append(s.price_snapshot)
        for s in list(a.appointment_services):
            await db.delete(s)
        await db.flush()
        for svc in nuovi_servizi:
            prima = concordati.get(svc.id)
            db.add(AppointmentService(
                appointment_id=a.id,
                service_id=svc.id,
                price_snapshot=prima.pop(0) if prima else float(svc.price),
            ))
    if spostato:
        from app.tasks.reminders import ATTESA_SPOSTAMENTO
        await db.commit()
        dopo.add_task(_avvisa_cliente, appointment_id, "spostamento", fra=ATTESA_SPOSTAMENTO)
    await db.flush()
    return await _risposta(db, await _load_appointment(db, appointment_id))


@router.post("/{appointment_id}/confirm", response_model=AppointmentOutWithNames)
async def confirm_appointment(
    appointment_id: int,
    dopo: BackgroundTasks,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
):
    a = await _load_appointment(db, appointment_id, blocca=True)
    if a.status != AppointmentStatus.pending:
        raise HTTPException(status_code=400, detail="Solo gli appuntamenti 'in attesa' possono essere confermati")
    a.status = AppointmentStatus.confirmed
    # Una richiesta di modifica della cliente: confermarla annulla
    # l'appuntamento che sostituisce, nella stessa transazione.
    await modifiche.applica_sostituzione(db, a)
    await lista_attesa.soddisfa(db, a.client_id, [s.service_id for s in a.appointment_services])
    # The row already exists here, so the worker would find it — but with the
    # old status. Committing first also means a request that fails afterwards
    # cannot leave the client holding a confirmation for an appointment that
    # was rolled back.
    await db.commit()
    dopo.add_task(_trigger_booking_confirmation, appointment_id)
    return await _risposta(db, await _load_appointment(db, appointment_id))


@router.post("/{appointment_id}/cancel", response_model=AppointmentOutWithNames)
async def cancel_appointment(
    appointment_id: int,
    payload: AppointmentReject,
    dopo: BackgroundTasks,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
):
    a = await _load_appointment(db, appointment_id, blocca=True)
    if a.status in (AppointmentStatus.completed, AppointmentStatus.cancelled, AppointmentStatus.rejected):
        raise HTTPException(status_code=400, detail="Appuntamento già terminato")
    # Una richiesta mai confermata non è un appuntamento annullato.
    tipo = "annullamento" if a.status == AppointmentStatus.confirmed else "rifiuto"
    a.status = AppointmentStatus.cancelled
    a.rejection_reason = payload.reason
    await modifiche.annulla_richieste_aperte(db, a)
    await db.commit()
    dopo.add_task(_avvisa_cliente, appointment_id, tipo)
    return await _risposta(db, await _load_appointment(db, appointment_id))


@router.post("/{appointment_id}/reject", response_model=AppointmentOutWithNames)
async def reject_appointment(
    appointment_id: int,
    payload: AppointmentReject,
    dopo: BackgroundTasks,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
):
    a = await _load_appointment(db, appointment_id, blocca=True)
    if a.status not in (AppointmentStatus.pending, AppointmentStatus.confirmed):
        raise HTTPException(status_code=400, detail="Stato non valido per il rifiuto")
    # Una richiesta mai confermata non è un appuntamento annullato.
    tipo = "annullamento" if a.status == AppointmentStatus.confirmed else "rifiuto"
    a.status = AppointmentStatus.rejected
    a.rejection_reason = payload.reason
    await modifiche.annulla_richieste_aperte(db, a)
    await db.commit()
    dopo.add_task(_avvisa_cliente, appointment_id, tipo)
    return await _risposta(db, await _load_appointment(db, appointment_id))


@router.post("/{appointment_id}/reschedule", response_model=AppointmentOutWithNames)
async def reschedule_appointment(
    appointment_id: int,
    payload: AppointmentReschedule,
    dopo: BackgroundTasks,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
):
    """Propone un altro orario: lo accetta o lo rifiuta la cliente dal portale.

    Nessuna schermata la usa; resta perché è nel contratto dell'app.
    """
    a = await _load_appointment(db, appointment_id, blocca=True)
    if a.status in modifiche.FINITI:
        raise HTTPException(status_code=400, detail="Appuntamento già terminato")
    proposta = istante_da_ingresso(payload.alternative_time)
    if proposta <= datetime.now(timezone.utc):
        raise HTTPException(status_code=400, detail="L'orario proposto è già passato")
    a.status = AppointmentStatus.rescheduled
    a.alternative_time = proposta
    await db.commit()
    dopo.add_task(_avvisa_cliente, appointment_id, "proposta")
    return await _risposta(db, await _load_appointment(db, appointment_id))


@router.post("/{appointment_id}/checkout", response_model=AppointmentOutWithNames)
async def checkout_appointment(
    appointment_id: int,
    payload: AppointmentCheckout,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(require_admin)],
):
    """Incassa: chiude la visita e registra il pagamento, in un passo solo.

    Prima erano due giri — «segna completato» dal calendario, poi la Cassa a
    ricreare a mano un incasso con cliente e importo — e il secondo si
    dimenticava. Qui il pagamento nasce già legato all'appuntamento e alla
    cliente, con l'importo dei servizi proposto.

    Solo admin, come tutta la cassa: i collaboratori chiudono la visita con
    «segna completato» e basta.

    Si incassa un appuntamento confermato (e così si completa) o uno già
    completato ma non ancora pagato. Due volte no: un secondo clic, o un
    secondo telefono sullo stesso appuntamento, raddoppierebbe l'incasso.
    Dopo uno storno sì: l'incasso stornato non conta più.

    Con importo zero solo se un buono regalo copre tutti i servizi: la visita
    si chiude e non nasce nessun incasso, perché quei soldi sono entrati alla
    vendita del buono. Gli eventuali prodotti si incassano come sempre.
    """
    # La riga bloccata prima di guardare se è già pagato: due richieste
    # insieme vedrebbero entrambe «non ancora» e incasserebbero entrambe.
    a = await _load_appointment(db, appointment_id, blocca=True)
    if a.status not in (AppointmentStatus.confirmed, AppointmentStatus.completed):
        raise HTTPException(
            status_code=400,
            detail="Si incassano solo appuntamenti confermati o già completati",
        )
    gia = incassi_validi(a.payments, PaymentType.service)
    if gia:
        totale = sum(float(p.amount) for p in gia)
        raise HTTPException(
            status_code=409,
            detail=f"Appuntamento già incassato (€{totale:.2f}).",
        )

    importo = round(payload.amount, 2)
    if importo == 0:
        buoni = coperto_da_buoni(a)
        listino = round(sum(s.price_snapshot for s in a.appointment_services), 2)
        if buoni <= 0 or buoni < listino:
            raise HTTPException(
                status_code=400,
                detail="Scrivi quanto incassi: nessun buono regalo copre tutta la visita.",
            )
        # Qui non nasce un incasso dei servizi a fermare il secondo clic.
        if a.status == AppointmentStatus.completed and (
            not payload.products or incassi_validi(a.payments, PaymentType.product)
        ):
            raise HTTPException(status_code=409, detail="Appuntamento già chiuso e saldato col buono.")

    if a.status == AppointmentStatus.confirmed:
        a.status = AppointmentStatus.completed
        nota = (payload.visit_notes or "").strip()
        if nota:
            a.visit_notes = nota
        await modifiche.annulla_richieste_aperte(db, a, modifiche.VISITA_FATTA)

    # `appointment=a` lo mette anche in `a.payments`, che la risposta legge;
    # `db.add` perché in SQLAlchemy 2 la relazione da sola non lo salva.
    if importo > 0:
        db.add(Payment(
            client_id=a.client_id,
            appointment=a,
            amount=importo,
            method=PaymentMethod(payload.method),
            type=PaymentType.service,
            created_by_id=current_user.id,
        ))
    if payload.products:
        await _vendi_prodotti(db, a, payload, current_user.id)
    await db.flush()
    return await _risposta(db, await _load_appointment(db, appointment_id))


async def _vendi_prodotti(db: AsyncSession, a: Appointment, payload: AppointmentCheckout, chi: int) -> None:
    """I prodotti comprati alla fine della visita: scalati e incassati.

    Tutto dentro la stessa transazione dell'incasso dei servizi: se un
    prodotto non basta, la richiesta fallisce intera — niente servizi
    incassati con mezza vendita, niente giacenza scalata senza il pagamento.
    """
    totale, descrizione, movimenti = await scala_venduti(
        db, payload.products, appointment_id=a.id,
        nota=f"Vendita all'incasso della visita #{a.id}",
    )
    # Un pagamento a parte, di tipo «prodotto»: il cruscotto separa già gli
    # incassi dei servizi da quelli della rivendita, e la nota dice in Cassa
    # cosa è stato venduto. Niente pagamento da zero se è tutto omaggio: la
    # giacenza scende lo stesso, perché il prodotto è uscito.
    if totale > 0:
        incasso = Payment(
            client_id=a.client_id,
            appointment=a,
            amount=totale,
            method=PaymentMethod(payload.method),
            type=PaymentType.product,
            notes=descrizione[:500],
            created_by_id=chi,
        )
        db.add(incasso)
        await collega(db, incasso, movimenti)


@router.post("/{appointment_id}/complete", response_model=AppointmentOutWithNames)
async def complete_appointment(
    appointment_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    payload: Optional[AppointmentComplete] = None,
):
    """Chiude una visita, con la sua nota se c'è.

    Il corpo è facoltativo: «segna completato» senza scrivere niente deve
    restare un clic solo, che è come lo si usa quando il salone è pieno.
    """
    a = await _load_appointment(db, appointment_id, blocca=True)
    if a.status != AppointmentStatus.confirmed:
        raise HTTPException(status_code=400, detail="Solo gli appuntamenti confermati possono essere completati")
    a.status = AppointmentStatus.completed
    if payload is not None and payload.visit_notes is not None:
        nota = payload.visit_notes.strip()
        # Una stringa vuota qui vuol dire «non ho scritto niente», non
        # «cancella quello che c'era»: la nota si svuota dal PUT, di proposito.
        if nota:
            a.visit_notes = nota
    await modifiche.annulla_richieste_aperte(db, a, modifiche.VISITA_FATTA)
    await db.flush()
    return await _risposta(db, await _load_appointment(db, appointment_id))
