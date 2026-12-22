"""Il quinto giro della revisione: l'agenda.

- il salone può incastrare due clienti, ma lo deve sapere prima di farlo;
- lo slot dura mezz'ora, qualunque cosa ci sia nelle impostazioni;
- chi si disattiva con appuntamenti aperti fa dire quanti sono;
- una richiesta senza risposta non blocca la cliente per sempre.
"""
import asyncio
from datetime import datetime, time, timedelta, timezone

import pytest
from sqlalchemy import func, select

from app.api.admin import appointments as admin_appointments
from app.models.appointment import Appointment, AppointmentService, AppointmentStatus
from app.models.collaborator import Collaborator
from app.models.service import Service
from app.services import modifiche
from app.utils.tempo import istante, oggi_salone
from tests.conftest import auth, giorno_lavorativo

ADMIN = "/api/admin/appointments"
MIEI = "/api/public/appointments"
GIORNO = giorno_lavorativo(oggi_salone() + timedelta(days=5))
CONTROLLA = {"controlla_sovrapposizioni": True}


def alle(ora: int, minuti: int = 0, giorno=GIORNO) -> datetime:
    return istante(giorno, time(ora, minuti))


def corpo(cliente, collaboratore, inizio, ore=1, servizi=()):
    return {
        "client_id": cliente.id, "collaborator_id": collaboratore.id,
        "start_time": inizio.isoformat(), "end_time": (inizio + timedelta(hours=ore)).isoformat(),
        "service_ids": [s.id for s in servizi],
    }


async def metti(db, cliente, collaboratore, inizio, *, ore=1, stato=AppointmentStatus.confirmed,
                servizi=(), **altro) -> Appointment:
    a = Appointment(
        client_id=cliente.id, collaborator_id=collaboratore.id, status=stato,
        start_time=inizio, end_time=inizio + timedelta(hours=ore), **altro,
    )
    db.add(a)
    await db.flush()
    for s in servizi:
        db.add(AppointmentService(appointment_id=a.id, service_id=s.id, price_snapshot=10))
    await db.commit()
    return a


async def quanti(db) -> int:
    return (await db.execute(select(func.count()).select_from(Appointment))).scalar_one()


@pytest.fixture
def cliente(other_client):
    return other_client


class TestSovrapposizioni:
    async def test_chi_lo_chiede_viene_avvisato_con_il_nome(
        self, client, db, admin_tokens, booking_config, collaborator, service, cliente,
    ):
        await metti(db, cliente, collaborator, alle(10))
        r = await client.post(
            ADMIN, headers=auth(admin_tokens), params=CONTROLLA,
            json=corpo(cliente, collaborator, alle(10, 30), servizi=[service]),
        )
        assert r.status_code == 409, r.text
        assert r.json()["motivo"] == "sovrapposizione"
        assert f"{cliente.first_name} {cliente.last_name} (10:00–11:00)" in r.json()["detail"]
        assert await quanti(db) == 1

    async def test_senza_chiederlo_si_salva_come_prima(
        self, client, db, admin_tokens, booking_config, collaborator, service, cliente,
    ):
        """Le app già installate avvisano da sole: per loro non cambia niente."""
        await metti(db, cliente, collaborator, alle(10))
        r = await client.post(
            ADMIN, headers=auth(admin_tokens),
            json=corpo(cliente, collaborator, alle(10), servizi=[service]),
        )
        assert r.status_code == 201, r.text
        assert await quanti(db) == 2

    @pytest.mark.parametrize("stato", [
        AppointmentStatus.cancelled, AppointmentStatus.rejected, AppointmentStatus.completed,
    ])
    async def test_un_posto_libero_non_avvisa(
        self, client, db, admin_tokens, booking_config, collaborator, service, cliente, stato,
    ):
        await metti(db, cliente, collaborator, alle(10), stato=stato)
        # E quello prima, che finisce quando questo comincia.
        await metti(db, cliente, collaborator, alle(9))
        r = await client.post(
            ADMIN, headers=auth(admin_tokens), params=CONTROLLA,
            json=corpo(cliente, collaborator, alle(10), servizi=[service]),
        )
        assert r.status_code == 201, r.text

    async def test_dentro_una_posa_non_avvisa(
        self, client, db, admin_tokens, booking_config, collaborator, service, cliente,
    ):
        colore = Service(
            name="Colore", category="Colore", price=60, duration_slots=4, slots_before_processing=1,
            processing_slots=2, bookable_online=True, is_active=True,
        )
        db.add(colore)
        await db.flush()
        await metti(db, cliente, collaborator, alle(10), ore=2, servizi=[colore])
        for inizio, atteso in ((alle(10, 30), 201), (alle(11), 409)):
            r = await client.post(
                ADMIN, headers=auth(admin_tokens), params=CONTROLLA,
                json=corpo(cliente, collaborator, inizio, servizi=[service]),
            )
            assert r.status_code == atteso, r.text

    async def test_spostare_avvisa_ma_non_di_se_stesso(
        self, client, db, admin_tokens, booking_config, collaborator, cliente,
    ):
        a = await metti(db, cliente, collaborator, alle(10))
        await metti(db, cliente, collaborator, alle(12))

        async def sposta(inizio, **params):
            return await client.put(
                f"{ADMIN}/{a.id}", headers=auth(admin_tokens), params=params,
                json={"start_time": inizio.isoformat(),
                      "end_time": (inizio + timedelta(hours=1)).isoformat()},
            )

        assert (await sposta(alle(10, 30), **CONTROLLA)).status_code == 200
        r = await sposta(alle(11, 30), **CONTROLLA)
        assert r.status_code == 409 and r.json()["motivo"] == "sovrapposizione"
        await db.refresh(a)
        assert a.start_time == alle(10, 30)
        assert (await sposta(alle(11, 30))).status_code == 200

    async def test_cambiare_solo_persona_o_solo_fine(
        self, client, db, admin_tokens, booking_config, collaborator, cliente,
    ):
        altra = Collaborator(first_name="Marta", last_name="Test", is_active=True)
        db.add(altra)
        await db.flush()
        await metti(db, cliente, altra, alle(10))
        a = await metti(db, cliente, collaborator, alle(10))
        await metti(db, cliente, collaborator, alle(11))
        for cambio in (
            {"collaborator_id": altra.id}, {"end_time": alle(11, 30).isoformat()},
        ):
            r = await client.put(
                f"{ADMIN}/{a.id}", headers=auth(admin_tokens), params=CONTROLLA, json=cambio,
            )
            assert r.status_code == 409, r.text
        # Le note si correggono anche se il posto è già condiviso.
        r = await client.put(
            f"{ADMIN}/{a.id}", headers=auth(admin_tokens), params=CONTROLLA, json={"notes": "x"},
        )
        assert r.status_code == 200

    async def test_la_modifica_chiesta_non_si_scontra_col_suo_originale(
        self, client, db, admin_tokens, booking_config, collaborator, cliente,
    ):
        vecchio = await metti(db, cliente, collaborator, alle(10))
        nuovo = await metti(
            db, cliente, collaborator, alle(15), stato=AppointmentStatus.pending,
            replaces_appointment_id=vecchio.id,
        )
        r = await client.put(
            f"{ADMIN}/{nuovo.id}", headers=auth(admin_tokens), params=CONTROLLA,
            json={"start_time": alle(10, 30).isoformat(), "end_time": alle(11, 30).isoformat()},
        )
        assert r.status_code == 200, r.text

    async def test_due_insieme_una_sola_passa(
        self, client, db, admin_tokens, booking_config, collaborator, service, cliente, monkeypatch,
    ):
        originale = admin_appointments.sovrapposti

        async def lenta(*args, **kwargs):
            esito = await originale(*args, **kwargs)
            await asyncio.sleep(0.3)
            return esito

        monkeypatch.setattr(admin_appointments, "sovrapposti", lenta)
        risposte = await asyncio.gather(*(
            client.post(
                ADMIN, headers=auth(admin_tokens), params=CONTROLLA,
                json=corpo(cliente, collaborator, alle(10), servizi=[service]),
            ) for _ in range(2)
        ))
        assert sorted(r.status_code for r in risposte) == [201, 409]

    async def test_salone_chiuso_resta_un_altro_409(
        self, client, db, admin_tokens, booking_config, collaborator, service, cliente,
    ):
        booking_config.closed_dates = [{"dal": GIORNO.isoformat(), "al": GIORNO.isoformat(), "nota": ""}]
        await db.commit()
        r = await client.post(
            ADMIN, headers=auth(admin_tokens), params=CONTROLLA,
            json=corpo(cliente, collaborator, alle(10), servizi=[service]),
        )
        assert r.status_code == 409
        assert "motivo" not in r.json()


class TestDurataSlot:
    @pytest.mark.parametrize("salvata", [0, 15, 60])
    async def test_un_valore_vecchio_non_conta(
        self, client, db, booking_config, client_tokens, collaborator, service, cliente, salvata,
    ):
        booking_config.slot_duration_minutes = salvata
        await db.commit()
        await metti(db, cliente, collaborator, alle(10, 30))
        r = await client.get("/api/public/availability", params={
            "collaborator_id": collaborator.id, "target_date": GIORNO.isoformat(),
            "service_id": service.id,
        })
        assert r.status_code == 200, r.text
        liberi = {datetime.fromisoformat(x) for x in r.json()}
        assert {alle(9), alle(9, 30), alle(11, 30)} <= liberi
        assert not {alle(10), alle(10, 30), alle(11)} & liberi

        r = await client.post(MIEI, headers=auth(client_tokens),
                              json=corpo(cliente, collaborator, alle(14), servizi=[service]))
        assert r.status_code == 201, r.text
        assert datetime.fromisoformat(r.json()["end_time"]) == alle(15)

    @pytest.mark.parametrize("campo,valore", [
        ("slot_duration_minutes", 60), ("slot_duration_minutes", 0),
        ("max_advance_days", 0), ("min_advance_hours", -1), ("min_cancel_hours", 1000),
        ("whatsapp_reminder_hours", 0), ("closed_weekdays", [7]),
    ])
    async def test_valori_senza_senso_rifiutati(
        self, client, admin_tokens, booking_config, campo, valore,
    ):
        r = await client.put("/api/admin/settings/booking", headers=auth(admin_tokens),
                             json={campo: valore})
        assert r.status_code == 422, r.text

    async def test_la_pagina_vecchia_salva_ancora(self, client, admin_tokens, booking_config):
        r = await client.put("/api/admin/settings/booking", headers=auth(admin_tokens),
                             json={"slot_duration_minutes": 30, "min_cancel_hours": 12})
        assert r.status_code == 200, r.text


class TestDisattivare:
    @pytest.mark.parametrize("metodo", ["PUT", "DELETE"])
    async def test_dice_quanti_appuntamenti_restano(
        self, client, db, admin_tokens, collaborator, cliente, metodo,
    ):
        await metti(db, cliente, collaborator, alle(10))
        await metti(db, cliente, collaborator, alle(15), stato=AppointmentStatus.pending)
        await metti(db, cliente, collaborator, alle(16), stato=AppointmentStatus.cancelled)
        await metti(db, cliente, collaborator, alle(10) - timedelta(days=30))

        async def disattiva(**params):
            return await client.request(
                metodo, f"/api/admin/collaborators/{collaborator.id}", params=params,
                headers=auth(admin_tokens), json={"is_active": False} if metodo == "PUT" else None,
            )

        r = await disattiva()
        assert r.status_code == 409, r.text
        assert (r.json()["motivo"], r.json()["quanti"]) == ("appuntamenti_futuri", 2)
        assert f"{GIORNO:%d/%m/%Y} alle 10:00" in r.json()["detail"]
        await db.refresh(collaborator)
        assert collaborator.is_active

        assert (await disattiva(anche_con_appuntamenti=True)).status_code in (200, 204)
        await db.refresh(collaborator)
        assert not collaborator.is_active

    async def test_senza_appuntamenti_nessuna_domanda(self, client, admin_tokens, collaborator):
        r = await client.put(f"/api/admin/collaborators/{collaborator.id}",
                             headers=auth(admin_tokens), json={"is_active": False})
        assert r.status_code == 200

    async def test_correggere_il_telefono_non_chiede_niente(
        self, client, db, admin_tokens, collaborator, cliente,
    ):
        await metti(db, cliente, collaborator, alle(10))
        r = await client.put(f"/api/admin/collaborators/{collaborator.id}",
                             headers=auth(admin_tokens), json={"phone": "+393330000009", "is_active": True})
        assert r.status_code == 200


class TestRichiesteSenzaRisposta:
    async def _mia(self, db, client_account, collaborator, inizio, **altro):
        from app.models.client import Client
        io = (await db.execute(
            select(Client).where(Client.account_id == client_account.id)
        )).scalar_one()
        altro.setdefault("stato", AppointmentStatus.pending)
        return await metti(db, io, collaborator, inizio, **altro)

    async def test_quelle_passate_non_contano(
        self, client, db, booking_config, client_account, client_tokens, collaborator, service,
    ):
        for giorni in (1, 2, 3):
            await self._mia(db, client_account, collaborator, alle(10) - timedelta(days=30 + giorni))

        async def chiedi(ora):
            return await client.post(MIEI, headers=auth(client_tokens), json={
                "client_id": 0, "collaborator_id": collaborator.id, "service_ids": [service.id],
                "start_time": alle(ora).isoformat(), "end_time": alle(ora + 1).isoformat(),
            })

        assert [(await chiedi(o)).status_code for o in (9, 11, 13, 15)] == [201, 201, 201, 429]

    async def test_una_richiesta_si_ritira_anche_all_ultimo(
        self, client, db, booking_config, client_account, client_tokens, collaborator,
    ):
        fra_poco = datetime.now(timezone.utc) + timedelta(hours=3)
        richiesta = await self._mia(db, client_account, collaborator, fra_poco)
        confermato = await self._mia(
            db, client_account, collaborator, fra_poco + timedelta(hours=1),
            stato=AppointmentStatus.confirmed,
        )
        elenco = {a["id"]: a for a in (await client.get(MIEI, headers=auth(client_tokens))).json()}
        assert elenco[richiesta.id]["change_deadline"] is None
        assert elenco[confermato.id]["change_deadline"] is not None

        r = await client.post(f"{MIEI}/{richiesta.id}/cancel", headers=auth(client_tokens))
        assert r.status_code == 200, r.text
        r = await client.post(f"{MIEI}/{confermato.id}/cancel", headers=auth(client_tokens))
        assert r.status_code == 400

    async def test_dopo_una_settimana_si_chiudono_da_sole(self, db, collaborator, cliente):
        ora = datetime.now(timezone.utc)
        vecchia = await metti(db, cliente, collaborator, ora - timedelta(days=8), stato=AppointmentStatus.pending)
        ieri = await metti(db, cliente, collaborator, ora - timedelta(days=1), stato=AppointmentStatus.pending)
        fatta = await metti(db, cliente, collaborator, ora - timedelta(days=9))
        assert await modifiche.chiudi_scadute(db) == 1
        await db.commit()
        for a in (vecchia, ieri, fatta):
            await db.refresh(a)
        assert vecchia.status == AppointmentStatus.cancelled and "scaduta" in vecchia.rejection_reason
        assert (ieri.status, fatta.status) == (AppointmentStatus.pending, AppointmentStatus.confirmed)


class TestCodiciDalWiFi:
    async def test_la_sesta_cliente_riceve_il_suo_codice(self, client, booking_config, monkeypatch):
        """Un IP solo per tutto il salone: il tetto stretto è per numero."""
        import app.api.public.guest as guest_api
        from app.rate_limit import limiter

        async def finto(to_phone, code):
            return None

        monkeypatch.setattr(guest_api, "send_verification_code_whatsapp", finto)
        limiter.enabled = True
        limiter.reset()
        try:
            stati = [
                (await client.post("/api/public/guest/code", json={
                    "first_name": "Prova", "last_name": f"N{n}", "phone": f"+3933300000{n:02d}",
                })).status_code
                for n in range(21)
            ]
        finally:
            limiter.reset()
        assert stati == [200] * 20 + [429]
