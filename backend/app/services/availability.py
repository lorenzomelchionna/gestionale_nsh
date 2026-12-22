"""
Slot availability logic.

A "slot" = MINUTI_SLOT (30 min) block of time.
A service with duration_slots=2 occupies 2 consecutive slots = 60 min.

**Due unità di misura, e non vanno mischiate.** Dentro questa funzione si
ragiona in *minuti dalla mezzanotte del salone*: è la scala su cui stanno gli
orari di lavoro, i permessi e i giorni straordinari, che a database sono
colonne `Time` senza fuso, cioè ore di orologio. Gli appuntamenti invece sono
*istanti* (`timestamptz`), e per entrare in quella griglia vanno convertiti con
`minuti_salone`. Il valore restituito torna a essere un istante, costruito con
`istante()`.

Fino al 2026-09-17 la conversione non c'era: gli slot nascevano da
`combine(data, ora, tzinfo=utc)` e gli appuntamenti entravano nella griglia con
`start_time.hour`, cioè l'ora UTC. Le due cose si compensavano fra loro — un
appuntamento e uno slot si bloccavano correttamente a vicenda — ma non
tornavano con gli orari di lavoro: d'estate il portale offriva le 11:00–20:00
per un salone aperto 09:00–19:00, lasciava prenotare a serranda abbassata e
teneva prenotabile un permesso.

È il motivo per cui le due conversioni qui sotto (riga degli appuntamenti e
riga degli slot) **vanno cambiate insieme**: correggerne una sola sposta la
griglia sotto i piedi dell'altra e apre doppie prenotazioni.
"""
from datetime import datetime, date, time, timedelta, timezone
from typing import List, Optional, Sequence
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import func, select, and_
from sqlalchemy.orm import selectinload
from app.models.collaborator import Collaborator, CollaboratorSchedule
from app.models.absence import Absence
from app.models.extra_day import CollaboratorExtraDay
from app.models.appointment import Appointment, AppointmentService, AppointmentStatus
from app.models.booking_config import BookingConfig
from app.utils.tempo import istante, minuti_salone

#: Fin dove prenotano le clienti, qualunque cosa dicano gli orari.
#:
#: Deciso il 2026-09-29: il salone chiude alle 19, e la fascia 19–20 la
#: prenota solo il salone, dal gestionale. Bastava finché ogni orario finiva
#: alle 19; il 6 ottobre un giorno straordinario fino alle 20:00 faceva
#: offrire al portale le 19:00 e le 19:30 di quel sabato. Il gestionale non
#: passa questo tetto (vedi `get_available_slots`), il portale sì. Deve
#: restare uguale a `CLOSE_HOUR` del calendario (`CalendarPage.tsx`).
CHIUSURA_PORTALE = time(19, 0)

#: Quanto dura uno slot, in minuti: il passo della griglia e l'unità in cui
#: sono scritte le durate dei servizi (`duration_slots`).
#:
#: Fisso, e non più letto dalle impostazioni: lì si poteva scegliere 15 o 60,
#: ma i servizi restavano scritti in mezz'ore. Con 15 un servizio da un'ora si
#: vendeva come mezz'ora, con 60 un appuntamento alle 10:30 non occupava né le
#: 10 né le 11, con 0 il calcolo qui sotto non finiva mai.
MINUTI_SLOT = 30

#: Gli stati che tengono occupato il posto in agenda.
OCCUPANO = (
    AppointmentStatus.confirmed,
    AppointmentStatus.pending,
    AppointmentStatus.rescheduled,
)


def busy_slot_offsets(services: Sequence) -> List[int]:
    """Gli slot, contati dall'inizio dell'appuntamento, in cui il collaboratore
    è davvero occupato.

    Serve per il tempo di posa: durante la posa di una tinta la cliente è in
    salone ma il collaboratore no, quindi quello slot può ospitare qualcun
    altro. Senza questo, un colore da due ore toglie due ore di agenda anche
    se il lavoro vero è un'ora.

    I servizi di un appuntamento si susseguono, quindi si accumula uno dopo
    l'altro. Un servizio senza posa occupa tutti i suoi slot: è il caso
    normale, ed è per questo che aggiungere il campo non ha cambiato niente
    per i servizi che c'erano già.
    """
    offsets: List[int] = []
    cursor = 0
    for svc in services:
        total = svc.duration_slots or 1
        posa = getattr(svc, "processing_slots", 0) or 0
        before = getattr(svc, "slots_before_processing", 0) or 0

        if posa <= 0 or before + posa >= total:
            # Nessuna posa, o una posa che non lascerebbe lavoro dopo di sé —
            # in quel caso non è una posa, è un appuntamento più corto.
            offsets.extend(range(cursor, cursor + total))
        else:
            offsets.extend(range(cursor, cursor + before))
            offsets.extend(range(cursor + before + posa, cursor + total))
        cursor += total
    return offsets


def tratti_occupati(
    inizio: datetime, fine: datetime, servizi: Sequence,
) -> List[tuple[datetime, datetime]]:
    """I tratti in cui un appuntamento impegna davvero il collaboratore.

    Le pose descrivono l'appuntamento solo se la somma dei servizi copre
    esattamente la fascia prenotata. Uno allungato a mano dall'agenda, o senza
    servizi collegati, non corrisponde più: lì si torna a occupare tutto, che
    è la scelta prudente — meglio un buco non sfruttato che due clienti
    sovrapposte.
    """
    slot = timedelta(minutes=MINUTI_SLOT)
    if servizi and sum(s.duration_slots or 1 for s in servizi) * slot == fine - inizio:
        return [
            (inizio + off * slot, inizio + (off + 1) * slot)
            for off in busy_slot_offsets(servizi)
        ]
    return [(inizio, fine)]


async def sovrapposti(
    db: AsyncSession, collaborator_id: int, inizio: datetime, fine: datetime,
    servizi: Sequence, escludi: Sequence[int] = (),
) -> List[Appointment]:
    """Gli appuntamenti che impegnano il collaboratore negli stessi minuti.

    Stesse regole di `get_available_slots`: contano gli stati che occupano e
    non le pose. Chi salva dopo averla letta deve prima prendere
    `blocca_agenda`, o due richieste insieme non si vedono.
    """
    candidati = (await db.execute(
        select(Appointment)
        .options(
            selectinload(Appointment.client),
            selectinload(Appointment.appointment_services)
            .selectinload(AppointmentService.service),
        )
        .where(
            Appointment.collaborator_id == collaborator_id,
            Appointment.start_time < fine,
            Appointment.end_time > inizio,
            Appointment.status.in_(OCCUPANO),
            Appointment.id.notin_(escludi),
        )
        .order_by(Appointment.start_time, Appointment.id)
    )).scalars().all()
    miei = tratti_occupati(inizio, fine, servizi)
    return [
        a for a in candidati
        if any(
            da < y and x < al
            for da, al in miei
            for x, y in tratti_occupati(
                a.start_time, a.end_time,
                [s.service for s in a.appointment_services if s.service is not None],
            )
        )
    ]


def salone_chiuso(cfg: Optional[BookingConfig], giorno: date) -> bool:
    """Se `giorno` cade in una delle chiusure per data del salone.

    Le date sono stringhe ISO nel JSON: confrontarle come stringhe ordina
    giusto, e risparmia di convertirle a ogni giorno del calendario.
    """
    if cfg is None or not cfg.closed_dates:
        return False
    g = giorno.isoformat()
    return any(c["dal"] <= g <= c["al"] for c in cfg.closed_dates)


async def blocca_agenda(db: AsyncSession, collaborator_id: int, giorno: date) -> None:
    """Mette in fila le prenotazioni per lo stesso collaboratore e giorno.

    Blocco consultivo di Postgres legato alla transazione: si libera da solo
    al commit o al rollback, quindi non c'è niente da rilasciare a mano e una
    richiesta che fallisce a metà non lascia l'agenda bloccata. Chi lo prende
    deve leggere gli slot *dopo*: in READ COMMITTED ogni istruzione vede ciò
    che il precedente titolare ha appena scritto.

    Chiave a due interi (collaboratore, giorno): non si sovrappone allo spazio
    delle chiavi a un intero, e collaboratori o giorni diversi non si
    aspettano a vicenda.
    """
    await db.execute(select(func.pg_advisory_xact_lock(collaborator_id, giorno.toordinal())))


async def get_available_slots(
    db: AsyncSession,
    collaborator_id: int,
    target_date: date,
    duration_slots: int,
    exclude_appointment_id: Optional[int] = None,
    busy_offsets: Optional[Sequence[int]] = None,
    chiusura: Optional[time] = None,
) -> List[datetime]:
    """Gli orari di inizio disponibili per una data e una durata.

    `duration_slots` è la durata totale (quanto dura per la cliente).
    `busy_offsets` dice quali di quegli slot impegnano il collaboratore: se
    non viene passato valgono tutti, cioè il comportamento di sempre.
    `chiusura`, se c'è, è l'ora entro cui ogni appuntamento deve finire anche
    quando l'orario di lavoro va oltre: è `CHIUSURA_PORTALE` per il portale,
    niente per il gestionale.
    """

    # 1. Load booking config
    cfg_result = await db.execute(select(BookingConfig).limit(1))
    cfg = cfg_result.scalar_one_or_none()
    # Salone chiuso quel giorno: vale per tutti i collaboratori e per ogni
    # strada che passa di qui — calendario del portale, elenco degli orari,
    # controllo della prenotazione, suggerimenti del gestionale.
    if salone_chiuso(cfg, target_date):
        return []
    slot_minutes = MINUTI_SLOT
    min_advance_hours = cfg.min_advance_hours if cfg else 2

    # 2. Le fasce di lavoro del giorno.
    #
    #    Erano due `scalar_one_or_none()`, ed erano gli ultimi due della
    #    stessa famiglia già chiusa sulle assenze: nessuna delle due tabelle
    #    ha un vincolo di unicità e `POST /api/admin/extra-days` non controlla
    #    niente, quindi due righe sulla stessa data si creano con due click.
    #    Da quel momento il calcolo **sollevava** per quel collaboratore in
    #    quel giorno, invece di rispondere: l'agenda smetteva di funzionare
    #    per un doppio click.
    #
    #    Più righe però non sono un errore da tollerare: sono il turno
    #    spezzato, che in un salone è la norma — mattina, pausa pranzo,
    #    pomeriggio. Quindi si tengono tutte come fasce separate invece di
    #    fonderle in una sola: unire 09–13 e 15–19 in 09–19 aprirebbe alle
    #    prenotazioni due ore in cui non c'è nessuno.
    extra_result = await db.execute(
        select(CollaboratorExtraDay)
        .where(
            and_(
                CollaboratorExtraDay.collaborator_id == collaborator_id,
                CollaboratorExtraDay.date == target_date,
            )
        )
        .order_by(CollaboratorExtraDay.start_time)
    )
    extra_days = extra_result.scalars().all()

    if extra_days:
        finestre = [
            (e.start_time, e.end_time)
            for e in extra_days
            if e.start_time and e.end_time
        ]
    else:
        # Load collaborator schedule for that weekday (Mon=0)
        weekday = target_date.weekday()
        sched_result = await db.execute(
            select(CollaboratorSchedule)
            .where(
                and_(
                    CollaboratorSchedule.collaborator_id == collaborator_id,
                    CollaboratorSchedule.day_of_week == weekday,
                    CollaboratorSchedule.is_working == True,
                )
            )
            .order_by(CollaboratorSchedule.start_time)
        )
        finestre = [
            (s.start_time, s.end_time)
            for s in sched_result.scalars().all()
            if s.start_time and s.end_time
        ]

    if not finestre:
        return []  # Not working that day

    # 3. Assenze. `scalars().all()` e non `scalar_one_or_none()`: con i permessi
    #    a ore più assenze possono coprire lo stesso giorno (una mattina di
    #    permesso dentro una settimana di ferie), e la vecchia forma avrebbe
    #    sollevato invece di rispondere.
    absence_result = await db.execute(
        select(Absence).where(
            and_(
                Absence.collaborator_id == collaborator_id,
                Absence.start_date <= target_date,
                Absence.end_date >= target_date,
            )
        )
    )
    absences = absence_result.scalars().all()

    # Un unico elenco di tratti occupati `[da, a)`, alimentato sia dai permessi
    # a ore sia dagli appuntamenti: per chi cerca uno slot libero le due cose
    # sono lo stesso ostacolo.
    #
    # Tratti e non minuti di partenza. Fino al 2026-12-22 qui c'era l'insieme
    # degli inizi (10:45, 11:15, …) confrontato con gli inizi della griglia:
    # un appuntamento o un permesso fuori dalla mezz'ora non coincideva con
    # nessuno slot e il portale vendeva quell'ora un'altra volta. Bastava
    # «Termina prima», o un appuntamento trascinato in coda a un altro.
    occupati: List[tuple[int, int]] = []
    for ab in absences:
        if ab.start_time is None or ab.end_time is None:
            return []  # Giornata intera: non resta niente da calcolare.
        occupati.append((
            ab.start_time.hour * 60 + ab.start_time.minute,
            ab.end_time.hour * 60 + ab.end_time.minute,
        ))

    # 4. Appuntamenti del giorno. I servizi servono per sapere quali slot
    #    impegnano davvero il collaboratore e quali sono posa.
    # La giornata del salone, non quella UTC: sono sfalsate di una o due ore, e
    # con i confini UTC un appuntamento di prima mattina finirebbe nel giorno
    # sbagliato — quindi non occuperebbe il suo slot.
    day_start = istante(target_date, time.min)
    day_end = istante(target_date + timedelta(days=1), time.min)
    appt_result = await db.execute(
        select(Appointment)
        .options(
            selectinload(Appointment.appointment_services)
            .selectinload(AppointmentService.service)
        )
        .where(
            and_(
                Appointment.collaborator_id == collaborator_id,
                Appointment.start_time >= day_start,
                # `<` e non `<=`: `day_end` è la mezzanotte del giorno dopo,
                # che appartiene già a quel giorno.
                Appointment.start_time < day_end,
                Appointment.status.in_(OCCUPANO),
                Appointment.id != exclude_appointment_id if exclude_appointment_id else True,
            )
        )
    )
    booked = appt_result.scalars().all()

    for a in booked:
        servizi = [s.service for s in a.appointment_services if s.service is not None]
        # `minuti_salone` e non `.hour`: `start_time` è un istante in UTC, e
        # leggerne l'ora così com'è lo collocherebbe una o due ore prima nella
        # griglia, cioè su slot che non sono i suoi.
        for da, al in tratti_occupati(a.start_time, a.end_time, servizi):
            inizio = minuti_salone(da)
            occupati.append((inizio, inizio + int((al - da).total_seconds() // 60)))

    # 5. Generate all possible start slots within working hours
    now_utc = datetime.now(timezone.utc)
    min_advance_minutes = min_advance_hours * 60

    # Quali slot del nuovo appuntamento impegnano il collaboratore. Di default
    # tutti; con una posa, solo quelli di lavoro — così un altro appuntamento
    # può incastrarsi proprio nel buco.
    needed = list(busy_offsets) if busy_offsets is not None else list(range(duration_slots))

    available: List[datetime] = []
    for inizio_fascia, fine_fascia in finestre:
        work_start = inizio_fascia.hour * 60 + inizio_fascia.minute
        work_end = fine_fascia.hour * 60 + fine_fascia.minute
        if chiusura is not None:
            work_end = min(work_end, chiusura.hour * 60 + chiusura.minute)

        slot_start = work_start
        # L'appuntamento deve stare **dentro** una fascia, non a cavallo di
        # due: con turno spezzato 09–13 e 15–19, un colore da due ore non può
        # cominciare alle 12 e proseguire dopo pranzo.
        while slot_start + duration_slots * slot_minutes <= work_end:
            all_free = not any(
                da < slot_start + (i + 1) * slot_minutes and slot_start + i * slot_minutes < a
                for i in needed
                for da, a in occupati
            )
            if all_free:
                # `istante()` e non `tzinfo=utc`: `slot_start` è un'ora di
                # orologio del salone, e va trasformata nell'istante in cui
                # quell'ora accade davvero.
                slot_dt = istante(target_date, time(slot_start // 60, slot_start % 60))
                # Respect min advance
                if (slot_dt - now_utc).total_seconds() / 60 >= min_advance_minutes:
                    available.append(slot_dt)
            slot_start += slot_minutes

    # Fasce sovrapposte (due righe che si accavallano) produrrebbero lo stesso
    # orario due volte, e chi legge l'elenco lo vedrebbe doppio.
    return sorted(set(available))
