"""Un impegno che non comincia a :00 o :30 occupa comunque il suo tempo.

Il calcolo confrontava i minuti di inizio: un appuntamento alle 10:15 segnava
occupati 10:15 e 10:45, che nella griglia delle mezz'ore non esistono, e il
portale vendeva le 10:00 e le 10:30 un'altra volta. Nel calendario bastano due
gesti normali per arrivarci: «Termina prima», o trascinare un appuntamento in
coda a un altro.
"""
from datetime import date, time, timedelta

import pytest

from app.models.absence import Absence, AbsenceType
from app.models.appointment import Appointment, AppointmentStatus
from app.services.availability import get_available_slots
from app.utils.tempo import istante, minuti_salone, oggi_salone
from tests.conftest import auth, giorno_lavorativo

pytestmark = pytest.mark.asyncio


@pytest.fixture
def giorno() -> date:
    return giorno_lavorativo(oggi_salone() + timedelta(days=3))


async def _occupa(db, collaborator, cliente, giorno, da: time, a: time) -> Appointment:
    appt = Appointment(
        client_id=cliente.id, collaborator_id=collaborator.id,
        start_time=istante(giorno, da), end_time=istante(giorno, a),
        status=AppointmentStatus.confirmed,
    )
    db.add(appt)
    await db.commit()
    return appt


async def _orari(db, collaborator, giorno, slot: int, **kw) -> set[str]:
    trovati = await get_available_slots(db, collaborator.id, giorno, slot, **kw)
    return {f"{minuti_salone(s) // 60:02d}:{minuti_salone(s) % 60:02d}" for s in trovati}


async def test_un_appuntamento_alle_10_15_toglie_le_mezzore_che_tocca(
    db, booking_config, collaborator, other_client, giorno
):
    await _occupa(db, collaborator, other_client, giorno, time(10, 15), time(11, 0))
    orari = await _orari(db, collaborator, giorno, 1)
    assert not {"10:00", "10:30"} & orari
    assert {"09:30", "11:00"} <= orari


async def test_un_servizio_lungo_non_ci_finisce_sopra(
    db, booking_config, collaborator, other_client, giorno
):
    await _occupa(db, collaborator, other_client, giorno, time(10, 45), time(11, 15))
    orari = await _orari(db, collaborator, giorno, 2)  # un'ora
    assert not {"10:00", "10:30", "11:00"} & orari
    assert {"09:30", "11:30"} <= orari


async def test_un_permesso_fuori_dalla_mezzora_blocca_tutto_il_suo_tratto(
    db, booking_config, collaborator, giorno
):
    db.add(Absence(
        collaborator_id=collaborator.id, type=AbsenceType.permit,
        start_date=giorno, end_date=giorno, start_time=time(10, 15), end_time=time(12, 15),
    ))
    await db.commit()
    orari = await _orari(db, collaborator, giorno, 1)
    assert not {"10:00", "10:30", "11:00", "11:30", "12:00"} & orari
    assert {"09:30", "12:30"} <= orari


async def test_attaccati_non_vuol_dire_sovrapposti(
    db, booking_config, collaborator, other_client, giorno
):
    """Il confine è libero: chi finisce alle 11:00 non toglie le 11:00."""
    await _occupa(db, collaborator, other_client, giorno, time(10, 0), time(11, 0))
    orari = await _orari(db, collaborator, giorno, 1)
    assert not {"10:00", "10:30"} & orari
    assert {"09:30", "11:00"} <= orari


async def test_la_posa_resta_prenotabile_anche_fuori_griglia(
    db, booking_config, collaborator, other_client, giorno
):
    """Lavoro–posa–lavoro sopra un impegno che sta tutto nella posa."""
    await _occupa(db, collaborator, other_client, giorno, time(10, 35), time(10, 55))
    assert "10:00" in await _orari(db, collaborator, giorno, 3, busy_offsets=[0, 2])
    assert "10:00" not in await _orari(db, collaborator, giorno, 3)


async def test_il_portale_rifiuta_la_prenotazione_sopra(
    client, db, booking_config, collaborator, service, other_client, client_tokens, giorno
):
    await _occupa(db, collaborator, other_client, giorno, time(10, 15), time(11, 0))
    inizio = istante(giorno, time(10, 0))
    risposta = await client.post("/api/public/appointments", headers=auth(client_tokens), json={
        "client_id": 0, "collaborator_id": collaborator.id, "service_ids": [service.id],
        "start_time": inizio.isoformat(), "end_time": (inizio + timedelta(hours=1)).isoformat(),
    })
    assert risposta.status_code == 409, risposta.text


class TestServiziDellaPrenotazione:
    async def _prenota(self, client, tokens, collaborator, giorno, servizi):
        inizio = istante(giorno, time(10, 0))
        return await client.post("/api/public/appointments", headers=auth(tokens), json={
            "client_id": 0, "collaborator_id": collaborator.id, "service_ids": servizi,
            "start_time": inizio.isoformat(), "end_time": inizio.isoformat(),
        })

    async def test_senza_servizi_no(
        self, client, db, booking_config, collaborator, other_client, client_tokens, giorno
    ):
        """Durata zero: passava anche sopra un orario occupato."""
        await _occupa(db, collaborator, other_client, giorno, time(10, 0), time(11, 0))
        risposta = await self._prenota(client, client_tokens, collaborator, giorno, [])
        assert risposta.status_code == 422, risposta.text

    async def test_un_elenco_senza_fine_no(
        self, client, booking_config, collaborator, service, client_tokens, giorno
    ):
        risposta = await self._prenota(client, client_tokens, collaborator, giorno, [service.id] * 21)
        assert risposta.status_code == 422, risposta.text

    async def test_un_servizio_eliminato_non_si_prenota_piu(
        self, client, db, booking_config, collaborator, service, admin_tokens, client_tokens, giorno
    ):
        eliminato = await client.delete(f"/api/admin/services/{service.id}", headers=auth(admin_tokens))
        assert eliminato.status_code < 300
        risposta = await self._prenota(client, client_tokens, collaborator, giorno, [service.id])
        assert risposta.status_code == 400
        assert service.name in risposta.json()["detail"]
        orari = await client.get("/api/public/availability", params={
            "collaborator_id": collaborator.id, "target_date": giorno.isoformat(), "service_ids": service.id,
        })
        assert orari.status_code == 404
