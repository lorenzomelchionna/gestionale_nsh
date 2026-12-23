"""Gli avvisi che non partono si ritentano, e il salone vede quelli mai arrivati.

Fino al 2026-12-23 con Brevo o Twilio giù per dieci minuti la conferma,
l'annullamento, lo spostamento, l'avviso allo staff e il buono si perdevano:
restava una riga nei log. Solo i promemoria riprovavano.
"""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio

from app.models.appointment import Appointment, AppointmentService, AppointmentStatus
from app.models.client import Client
from app.models.registro_messaggi import RegistroMessaggio
from app.services.registro import avvisi_non_arrivati
from app.tasks import reminders
from app.utils import email as email_util
from tests.conftest import auth

S = AppointmentStatus


@pytest.fixture
def posta(monkeypatch, engine):
    """La posta, che fallisce le prime `giu` volte (o verso `rotti`)."""
    class Posta:
        giu = 0
        rotti: set[str] = set()
        prove: list[str] = []
        arrivate: list[tuple[str, str]] = []
        durante = None

    p = Posta()
    p.prove, p.arrivate, p.rotti = [], [], set()

    async def manda(to, subject, html_body, **_):
        p.prove.append(to)
        if p.durante:
            await p.durante()
        if len(p.prove) <= p.giu or to in p.rotti:
            raise RuntimeError("Brevo giù")
        p.arrivate.append((to, html_body))

    monkeypatch.setattr(email_util, "send_email", manda)
    monkeypatch.setattr(reminders, "_accoda_avviso", lambda *a: p.__dict__.setdefault("push", []).append(a))
    return p


@pytest_asyncio.fixture
async def appuntamento(db, collaborator, service):
    c = Client(first_name="Giulia", last_name="Prova", email="giulia@example.com")
    db.add(c)
    await db.flush()
    inizio = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(days=5)
    a = Appointment(client_id=c.id, collaborator_id=collaborator.id, start_time=inizio,
                    end_time=inizio + timedelta(minutes=30), status=S.confirmed)
    db.add(a)
    await db.flush()
    db.add(AppointmentService(appointment_id=a.id, service_id=service.id, price_snapshot=20))
    await db.commit()
    return a


async def _esegui(compito, *argomenti):
    """Il compito vero, coi suoi tentativi: `apply` li fa senza aspettare."""
    return await asyncio.to_thread(compito.apply, args=argomenti)


class TestTentativi:
    async def test_la_conferma_arriva_quando_brevo_torna(self, db, posta, appuntamento):
        posta.giu = 2
        await _esegui(reminders.send_booking_confirmation_task, appuntamento.id)
        await db.refresh(appuntamento)
        assert len(posta.prove) == 3 and len(posta.arrivate) == 1
        assert appuntamento.confirmation_sent_at is not None

    async def test_dopo_l_ultimo_tentativo_si_arrende(self, db, posta, appuntamento):
        posta.giu = 99
        esito = await _esegui(reminders.send_booking_confirmation_task, appuntamento.id)
        assert esito.state == "FAILURE"
        assert len(posta.prove) == 1 + len(reminders.ATTESE)

    async def test_ogni_attesa_sta_sotto_l_ora(self):
        """Oltre, Redis consegna il compito una seconda volta."""
        assert all(a < 3600 for a in reminders.ATTESE)
        assert list(reminders.ATTESE) == sorted(reminders.ATTESE)

    async def test_senza_canali_non_si_ritenta(self, db, posta, appuntamento):
        (await db.get(Client, appuntamento.client_id)).email = None
        await db.commit()
        esito = await _esegui(reminders.send_booking_confirmation_task, appuntamento.id)
        assert esito.state == "SUCCESS" and posta.prove == []

    async def test_annullato_prima_della_conferma(self, db, posta, appuntamento):
        appuntamento.status = S.cancelled
        await db.commit()
        await _esegui(reminders.send_booking_confirmation_task, appuntamento.id)
        assert posta.prove == []

    async def test_allo_staff_si_ritenta_solo_chi_manca(
        self, db, posta, appuntamento, admin_user, collaborator
    ):
        posta.rotti = {admin_user.email}
        await _esegui(reminders.notify_new_booking, appuntamento.id)
        assert posta.prove.count(collaborator.email) == 1
        assert posta.prove.count(admin_user.email) == 1 + len(reminders.ATTESE)
        assert posta.push == [("prenotazione", appuntamento.id)], "ai telefoni una volta sola"

    async def test_chi_non_lavora_piu_non_riceve(self, db, posta, appuntamento, admin_user, collaborator):
        collaborator.is_active = False
        await db.commit()
        await _esegui(reminders.notify_client_cancellation, appuntamento.id)
        assert posta.prove == [admin_user.email]


class TestSpostamento:
    async def _sposta(self, db, a, ore=2):
        a.spostato_da = a.spostato_da or a.start_time
        a.start_time += timedelta(hours=ore)
        a.end_time += timedelta(hours=ore)
        await db.commit()

    async def test_l_orario_di_prima_resta_finche_non_arriva(self, db, posta, appuntamento):
        prima = appuntamento.start_time
        await self._sposta(db, appuntamento)
        posta.giu = 99
        await _esegui(reminders.avvisa_cliente, appuntamento.id, "spostamento")
        await db.refresh(appuntamento)
        assert appuntamento.spostato_da == prima

        posta.giu = 0
        await _esegui(reminders.avvisa_cliente, appuntamento.id, "spostamento")
        await db.refresh(appuntamento)
        assert appuntamento.spostato_da is None and len(posta.arrivate) == 1

    async def test_spostato_di_nuovo_durante_l_invio(self, db, posta, appuntamento, session_factory):
        """Conosce l'orario appena scritto, non quello di adesso."""
        await self._sposta(db, appuntamento)
        detto = appuntamento.start_time

        async def intanto():
            posta.durante = None
            # Dal calendario si lavora anche mentre l'email parte.
            async with session_factory() as altra:
                await self._sposta(altra, await altra.get(Appointment, appuntamento.id), 3)

        posta.durante = intanto
        await asyncio.wait_for(_esegui(reminders.avvisa_cliente, appuntamento.id, "spostamento"), 10)
        await db.refresh(appuntamento)
        assert appuntamento.spostato_da == detto

        await _esegui(reminders.avvisa_cliente, appuntamento.id, "spostamento")
        await db.refresh(appuntamento)
        assert appuntamento.spostato_da is None and len(posta.arrivate) == 2

    async def test_due_worker_insieme_un_avviso_solo(self, db, posta, appuntamento):
        await self._sposta(db, appuntamento)
        posta.durante = lambda: asyncio.sleep(0.3)
        await asyncio.gather(*(
            _esegui(reminders.avvisa_cliente, appuntamento.id, "spostamento") for _ in range(2)
        ))
        assert len(posta.arrivate) == 1

    async def test_rimesso_in_agenda_niente_annullamento(self, db, posta, appuntamento):
        await _esegui(reminders.avvisa_cliente, appuntamento.id, "annullamento")
        assert posta.prove == []


class TestPromemoria:
    @pytest_asyncio.fixture
    async def domani(self, db, appuntamento):
        appuntamento.start_time = datetime.now(timezone.utc) + timedelta(hours=20)
        appuntamento.end_time = appuntamento.start_time + timedelta(minutes=30)
        await db.commit()
        return appuntamento

    async def test_due_giri_insieme_un_promemoria(self, db, posta, domani):
        posta.durante = lambda: asyncio.sleep(0.3)
        await asyncio.gather(*(asyncio.to_thread(
            reminders._run_async, reminders._async_send_reminders()) for _ in range(2)))
        await db.refresh(domani)
        assert len(posta.arrivate) == 1 and domani.reminder_sent

    async def test_ognuno_si_salva_subito(self, db, posta, domani, monkeypatch):
        """Il worker muore al secondo: il primo resta segnato."""
        a2 = Appointment(client_id=domani.client_id, collaborator_id=domani.collaborator_id,
                         start_time=domani.start_time + timedelta(hours=1),
                         end_time=domani.end_time + timedelta(hours=1), status=S.confirmed)
        db.add(a2)
        await db.commit()

        async def muore():
            if len(posta.prove) == 2:
                raise KeyboardInterrupt

        posta.durante = muore
        try:
            await reminders._async_send_reminders()
        except KeyboardInterrupt:
            pass
        await db.refresh(domani)
        await db.refresh(a2)
        assert [domani.reminder_sent, a2.reminder_sent].count(True) == 1

    async def test_aspetta_chi_sta_spostando(self, db, posta, domani):
        domani.spostato_da = domani.start_time - timedelta(hours=1)
        await db.commit()
        await reminders._async_send_reminders()
        assert posta.prove == []

    async def test_ma_non_per_sempre(self, db, posta, domani):
        """L'avviso di spostamento non è mai arrivato: il promemoria serve di più."""
        domani.spostato_da = domani.start_time - timedelta(hours=1)
        domani.updated_at = datetime.now(timezone.utc) - timedelta(minutes=10)
        await db.commit()
        await reminders._async_send_reminders()
        assert len(posta.arrivate) == 1


class TestSullAppuntamento:
    async def _riga(self, db, a, tipo, canale, stato):
        db.add(RegistroMessaggio(appointment_id=a.id, tipo=tipo, canale=canale, stato=stato, destinatario="x"))
        await db.commit()

    async def test_si_vede_finche_non_arriva(self, client, db, collab_tokens, appuntamento):
        async def letto():
            r = await client.get(f"/api/admin/appointments/{appuntamento.id}", headers=auth(collab_tokens))
            assert r.status_code == 200, r.text
            return r.json()["avviso_non_arrivato"]

        assert await letto() is None
        await self._riga(db, appuntamento, "conferma", "email", "errore")
        assert await letto() == "conferma"
        await self._riga(db, appuntamento, "conferma", "email", "inviato")
        assert await letto() is None

    async def test_basta_un_canale(self, db, appuntamento):
        await self._riga(db, appuntamento, "spostamento", "email", "errore")
        await self._riga(db, appuntamento, "spostamento", "whatsapp", "consegnato")
        assert await avvisi_non_arrivati(db, [appuntamento.id]) == {}

    async def test_conta_l_ultimo_avviso(self, db, appuntamento):
        await self._riga(db, appuntamento, "conferma", "email", "errore")
        await self._riga(db, appuntamento, "spostamento", "email", "inviato")
        assert await avvisi_non_arrivati(db, [appuntamento.id]) == {}
        await self._riga(db, appuntamento, "annullamento", "email", "non_consegnato")
        assert await avvisi_non_arrivati(db, [appuntamento.id]) == {appuntamento.id: "annullamento"}

    async def test_gli_avvisi_allo_staff_non_contano(self, db, appuntamento):
        await self._riga(db, appuntamento, "avviso_nuova_prenotazione", "email", "errore")
        assert await avvisi_non_arrivati(db, [appuntamento.id]) == {}
