"""I punti minori dell'agenda trovati dalla revisione del 2026-12-22."""
import asyncio
from datetime import date, datetime, time, timedelta, timezone

import pytest
import pytest_asyncio
from sqlalchemy import event, func, select

from app.models.absence import Absence, AbsenceType
from app.models.appointment import Appointment, AppointmentService, AppointmentStatus
from app.models.client import Client
from app.models.payment import Payment
from app.services.modifiche import VISITA_FATTA
from app.utils.tempo import istante, oggi_salone
from tests.conftest import auth

pytestmark = pytest.mark.asyncio
ADMIN = "/api/admin/appointments"
PORTALE = "/api/public/appointments"


def _lavorativo(fra: int = 7) -> date:
    g = oggi_salone() + timedelta(days=fra)
    return g + timedelta(days=1) if g.weekday() == 6 else g


@pytest_asyncio.fixture
async def giulia(db, client_account) -> Client:
    return (await db.execute(select(Client).where(Client.account_id == client_account.id))).scalar_one()


@pytest_asyncio.fixture
async def crea(db, collaborator, service, booking_config):
    async def _crea(cliente, inizio=None, **campi):
        inizio = inizio or istante(_lavorativo(), time(10))
        a = Appointment(
            client_id=cliente.id, collaborator_id=collaborator.id, start_time=inizio,
            end_time=inizio + timedelta(hours=1),
            **{"status": AppointmentStatus.confirmed, **campi},
        )
        db.add(a)
        await db.flush()
        db.add(AppointmentService(appointment_id=a.id, service_id=service.id, price_snapshot=25.0))
        await db.commit()
        return a
    return _crea


async def _stato(db, a):
    return (await db.execute(select(Appointment.status).where(Appointment.id == a.id))).scalar_one()


class TestDueInsieme:
    async def test_la_cliente_ritira_mentre_il_salone_conferma(
        self, client, db, crea, giulia, admin_tokens, client_tokens,
    ):
        """Uno dei due deve sentirsi dire di no: lei leggeva «cancellato» e in
        agenda restava confermato."""
        a = await crea(giulia, status=AppointmentStatus.pending)
        conferma, ritiro = await asyncio.gather(
            client.post(f"{ADMIN}/{a.id}/confirm", headers=auth(admin_tokens)),
            client.post(f"{PORTALE}/{a.id}/cancel", headers=auth(client_tokens)),
        )
        if ritiro.status_code == 200:
            assert await _stato(db, a) == AppointmentStatus.cancelled
        else:
            assert conferma.status_code == 200
            assert await _stato(db, a) == AppointmentStatus.confirmed

    async def test_incassa_e_annulla(self, client, db, crea, giulia, admin_tokens):
        a = await crea(giulia)
        await asyncio.gather(
            client.post(f"{ADMIN}/{a.id}/checkout", json={"method": "contanti", "amount": 25}, headers=auth(admin_tokens)),
            client.post(f"{ADMIN}/{a.id}/cancel", json={}, headers=auth(admin_tokens)),
        )
        incassi = (await db.execute(select(func.count()).select_from(Payment))).scalar_one()
        assert (await _stato(db, a), incassi) in (
            (AppointmentStatus.completed, 1), (AppointmentStatus.cancelled, 0),
        )

    async def test_il_tetto_delle_richieste_regge_a_dieci_insieme(
        self, client, db, giulia, client_tokens, collaborator, service, booking_config,
    ):
        inizi = [istante(_lavorativo(d), time(9 + d % 8)) for d in range(3, 13)]
        risposte = await asyncio.gather(*(
            client.post(PORTALE, headers=auth(client_tokens), json={
                "client_id": 0, "collaborator_id": collaborator.id, "service_ids": [service.id],
                "start_time": i.isoformat(), "end_time": i.isoformat(),
            }) for i in inizi
        ))
        assert sum(r.status_code == 201 for r in risposte) == 3


class TestSalvareUnAppuntamento:
    def _corpo(self, cliente, collaborator, service, **campi):
        g = _lavorativo().isoformat()
        return {
            "client_id": cliente.id, "collaborator_id": collaborator.id, "service_ids": [service.id],
            "start_time": f"{g}T10:00:00", "end_time": f"{g}T11:00:00", **campi,
        }

    async def test_l_ora_senza_fuso_e_quella_del_salone(
        self, client, db, admin_tokens, other_client, collaborator, service,
    ):
        r = await client.post(ADMIN, json=self._corpo(other_client, collaborator, service), headers=auth(admin_tokens))
        assert r.status_code == 201, r.text
        inizio = (await db.execute(select(Appointment.start_time))).scalar_one()
        assert inizio == istante(_lavorativo(), time(10))

    @pytest.mark.parametrize("campi", [
        {"client_id": 9999}, {"collaborator_id": 9999}, {"service_ids": [9999]},
        {"end_time": "2027-01-01T09:00:00", "start_time": "2027-01-01T10:00:00"},
    ])
    async def test_i_dati_impossibili_hanno_un_messaggio(
        self, client, admin_tokens, other_client, collaborator, service, campi,
    ):
        r = await client.post(ADMIN, json=self._corpo(other_client, collaborator, service, **campi), headers=auth(admin_tokens))
        assert r.status_code == 400 and r.json()["detail"], r.text

    async def test_stato_sconosciuto_nel_filtro(self, client, admin_tokens):
        r = await client.get(ADMIN, params={"status": "boh"}, headers=auth(admin_tokens))
        assert r.status_code == 400

    async def test_solo_l_inizio_oltre_la_fine(self, client, admin_tokens, crea, other_client):
        a = await crea(other_client)
        r = await client.put(
            f"{ADMIN}/{a.id}", json={"start_time": a.end_time.isoformat()}, headers=auth(admin_tokens))
        assert r.status_code == 400


class TestModificare:
    async def test_i_servizi_di_prima_tengono_il_prezzo(
        self, client, admin_tokens, crea, other_client, service, unoffered_service,
    ):
        """Concordato a 25, oggi a listino 30: aggiungere il colore non lo cambia."""
        a = await crea(other_client)
        r = await client.put(
            f"{ADMIN}/{a.id}", json={"service_ids": [service.id, unoffered_service.id]}, headers=auth(admin_tokens))
        assert r.status_code == 200, r.text
        assert r.json()["service_names"] == ["Taglio test", "Colore test"]
        assert r.json()["total_price"] == 85.0

    @pytest.mark.parametrize("servizi", [[], [9999]])
    async def test_servizi_che_non_ci_sono(self, client, admin_tokens, crea, other_client, servizi):
        a = await crea(other_client)
        r = await client.put(f"{ADMIN}/{a.id}", json={"service_ids": servizi}, headers=auth(admin_tokens))
        assert r.status_code == 400

    async def test_su_una_visita_chiusa_solo_le_note(self, client, admin_tokens, crea, other_client, service):
        a = await crea(other_client, status=AppointmentStatus.completed)
        url, h = f"{ADMIN}/{a.id}", auth(admin_tokens)
        dopo = (a.end_time + timedelta(hours=1)).isoformat()
        assert (await client.put(url, json={"end_time": dopo}, headers=h)).status_code == 400
        assert (await client.put(url, json={"service_ids": [service.id]}, headers=h)).status_code == 400
        # Una pagina che rimanda anche l'orario com'era non dà fastidio.
        r = await client.put(url, json={"end_time": a.end_time.isoformat(), "visit_notes": "7.3"}, headers=h)
        assert r.status_code == 200 and r.json()["visit_notes"] == "7.3"


class TestOrarioProposto:
    async def test_solo_su_un_appuntamento_vivo_e_nel_futuro(self, client, admin_tokens, crea, other_client):
        fatto = await crea(other_client, status=AppointmentStatus.completed)
        vivo = await crea(other_client)
        domani = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
        ieri = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
        h = auth(admin_tokens)
        for a, quando in ((fatto, domani), (vivo, ieri)):
            r = await client.post(f"{ADMIN}/{a.id}/reschedule", json={"alternative_time": quando}, headers=h)
            assert r.status_code == 400

    @pytest.mark.parametrize("come", ["preso", "passato", "libero"])
    async def test_accettare(self, client, db, client_tokens, crea, giulia, other_client, come, monkeypatch):
        import app.api.public.booking as booking_api
        conferme = []
        monkeypatch.setattr(booking_api, "_trigger_confirmation", conferme.append)
        nuovo = istante(_lavorativo(), time(15))
        if come == "preso":
            await crea(other_client, inizio=nuovo + timedelta(minutes=30))
        if come == "passato":
            nuovo = datetime.now(timezone.utc) - timedelta(days=30)
        a = await crea(
            giulia, status=AppointmentStatus.rescheduled, alternative_time=nuovo,
            reminder_sent=True, whatsapp_reminder_sent=True,
        )
        r = await client.post(f"{PORTALE}/{a.id}/accept-alternative", headers=auth(client_tokens))
        await db.refresh(a)
        if come == "libero":
            assert r.status_code == 200, r.text
            assert (a.status, a.start_time, a.reminder_sent) == (AppointmentStatus.confirmed, nuovo, False)
            assert conferme == [a.id]
        else:
            assert r.status_code == 409 and a.status == AppointmentStatus.rescheduled


async def test_la_visita_fatta_dice_perche_la_modifica_si_chiude(
    client, db, crea, giulia, admin_tokens,
):
    a = await crea(giulia)
    m = await crea(giulia, status=AppointmentStatus.pending, replaces_appointment_id=a.id,
                   inizio=istante(_lavorativo(), time(16)))
    await client.post(f"{ADMIN}/{a.id}/complete", headers=auth(admin_tokens))
    await db.refresh(m)
    assert (m.status, m.rejection_reason) == (AppointmentStatus.cancelled, VISITA_FATTA)


class TestCalendarioPubblico:
    async def _chiedi(self, client, collaborator, service, dal, al):
        return await client.get("/api/public/availability/calendar", params={
            "collaborator_id": collaborator.id, "service_id": service.id, "start_date": dal, "end_date": al,
        })

    async def test_due_mesi_con_poche_letture(self, client, engine, collaborator, service, booking_config):
        """Erano circa trecento query, senza accesso."""
        oggi = oggi_salone()
        from sqlalchemy import Engine
        quante = []

        def conta(conn, cursor, statement, *a):
            quante.append(statement)
        event.listen(Engine, "before_cursor_execute", conta)
        try:
            r = await self._chiedi(client, collaborator, service, oggi, oggi + timedelta(days=60))
        finally:
            event.remove(Engine, "before_cursor_execute", conta)
        assert r.status_code == 200 and len(r.json()) == 61
        assert any(g["slots"] for g in r.json())
        assert len(quante) < 20, quante

    async def test_dice_lo_stesso_dell_elenco_degli_orari(
        self, client, db, collaborator, service, booking_config, crea, other_client,
    ):
        g = _lavorativo()
        await crea(other_client)
        db.add(Absence(collaborator_id=collaborator.id, start_date=g, end_date=g,
                       start_time=time(14), end_time=time(16), type=AbsenceType.permit))
        await db.commit()
        calendario = (await self._chiedi(client, collaborator, service, g, g + timedelta(days=8))).json()
        for giorno in calendario:
            orari = (await client.get("/api/public/availability", params={
                "collaborator_id": collaborator.id, "service_id": service.id, "target_date": giorno["date"],
            })).json()
            assert len(orari) == giorno["slots"], giorno

    async def test_date_estreme(self, client, collaborator, service, booking_config):
        for dal, al in (("9999-12-01", "9999-12-31"), ("0001-01-01", "0001-01-05")):
            r = await self._chiedi(client, collaborator, service, dal, al)
            assert r.status_code == 200 and not any(g["slots"] for g in r.json())
        r = await client.get("/api/public/availability", params={
            "collaborator_id": collaborator.id, "service_id": service.id, "target_date": "0001-01-01"})
        assert r.status_code == 200 and r.json() == []


async def test_le_malattie_dei_colleghi_restano_dell_admin(
    client, db, collaborator, hidden_collaborator, collaborator_user, collab_tokens, admin_tokens,
):
    collaborator.user_id = collaborator_user.id
    oggi = oggi_salone()
    for c in (collaborator, hidden_collaborator):
        db.add(Absence(collaborator_id=c.id, start_date=oggi, end_date=oggi, type=AbsenceType.sick, notes="influenza"))
    await db.commit()

    async def leggi(token):
        r = await client.get("/api/admin/absences", params={"start_date": oggi, "end_date": oggi}, headers=auth(token))
        return {a["collaborator_id"]: (a["type"], a["notes"]) for a in r.json()}

    assert set((await leggi(admin_tokens)).values()) == {("malattia", "influenza")}
    assert await leggi(collab_tokens) == {
        collaborator.id: ("malattia", "influenza"), hidden_collaborator.id: ("altro", None),
    }
    r = await client.get(f"/api/admin/absences/{hidden_collaborator.id}", headers=auth(collab_tokens))
    assert (r.json()[0]["type"], r.json()[0]["notes"]) == ("altro", None)


async def test_cambiare_la_data_di_una_spesa(client, admin_tokens):
    h = auth(admin_tokens)
    r = await client.post("/api/admin/expenses", headers=h, json={
        "description": "Luce", "amount": 80, "category": "Utenze", "date": "2026-12-01"})
    url = f"/api/admin/expenses/{r.json()['id']}"
    r = await client.put(url, headers=h, json={"date": "2026-12-03"})
    assert r.status_code == 200 and r.json()["date"] == "2026-12-03", r.text
    assert (await client.put(url, headers=h, json={"date": None})).status_code == 422


async def test_un_servizio_inesistente_non_si_assegna(client, admin_tokens, collaborator, service):
    url = f"/api/admin/collaborators/{collaborator.id}/services"
    r = await client.put(url, headers=auth(admin_tokens), json=[service.id, 9999])
    assert r.status_code == 400
    r = await client.put(url, headers=auth(admin_tokens), json=[service.id, service.id])
    assert r.status_code == 200 and r.json()["service_ids"] == [service.id]


async def test_l_anno_nel_grafico_torna_col_riquadro(client, db, admin_tokens, crea, other_client):
    h = auth(admin_tokens)
    adesso = datetime.now(timezone.utc)
    await crea(other_client, inizio=adesso - timedelta(minutes=5))
    await crea(other_client, inizio=adesso + timedelta(days=2))
    stats = {
        p: (await client.get("/api/admin/dashboard/stats", params={"period": p}, headers=h)).json()["appointment_count"]
        for p in ("today", "week", "year")
    }
    grafico = (await client.get("/api/admin/dashboard/yearly-chart", headers=h)).json()
    assert stats["today"] <= stats["week"] <= stats["year"]
    assert sum(m["appointments"] for m in grafico) == stats["year"]
