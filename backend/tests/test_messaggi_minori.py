"""I punti minori su messaggi, chat e dati vecchi (revisione del 2026-12-22)."""
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import event, select

from app.models.appointment import Appointment, AppointmentStatus
from app.models.chat import ChatMessage, Conversation, MessageDirection
from app.models.client import Client, ClientAccount
from app.models.guest_phone_code import GuestPhoneCode
from app.models.registro_messaggi import RegistroMessaggio
from app.services import registrazioni_abbandonate
from tests.conftest import auth

pytestmark = pytest.mark.asyncio
ADESSO = datetime.now(timezone.utc)


@pytest.fixture
def compiti_nel_db_di_test(monkeypatch, session_factory):
    import app.database as database

    class Motore:
        async def dispose(self):
            pass
    monkeypatch.setattr(database, "create_task_session_factory", lambda: (Motore(), session_factory))


async def _visita(db, cliente, collaborator, giorni_fa, stato=AppointmentStatus.completed):
    inizio = ADESSO - timedelta(days=giorni_fa)
    a = Appointment(client_id=cliente.id, collaborator_id=collaborator.id, status=stato,
                    start_time=inizio, end_time=inizio + timedelta(hours=1))
    db.add(a)
    await db.commit()
    return a


async def test_inattive_contano_le_visite_non_le_disdette(client, db, admin_tokens, collaborator):
    vecchia = ADESSO - timedelta(days=400)
    schede = {n: Client(first_name=n, last_name="T", email=f"{n}@nsh-test.it", created_at=vecchia)
              for n in ("disdetta", "attiva", "maivenuta", "nuova")}
    schede["nuova"].created_at = ADESSO - timedelta(days=1)
    db.add_all(schede.values())
    await db.commit()
    await _visita(db, schede["disdetta"], collaborator, 380)
    await _visita(db, schede["disdetta"], collaborator, 10, AppointmentStatus.cancelled)
    await _visita(db, schede["attiva"], collaborator, 10)
    r = await client.post("/api/admin/messaging/preview", headers=auth(admin_tokens), json={
        "subject": "x", "body": "x", "filter": {"type": "inactive", "inactive_days": 90}, "channel": "both"})
    assert {c["first_name"] for c in r.json()["recipients"]} == {"disdetta", "maivenuta"}


class TestPromemoriaCheNonPassa:
    async def _falliti(self, db, a, quanti, ore_fa=0.0, tipo="promemoria"):
        for i in range(quanti):
            db.add(RegistroMessaggio(
                canale="whatsapp", tipo=tipo, destinatario="+39", appointment_id=a.id, stato="errore",
                creato_il=datetime.now(timezone.utc) - timedelta(hours=ore_fa, seconds=quanti - i)))
        await db.commit()

    @pytest.mark.parametrize("quanti,ore_fa,riprova", [
        (0, 0, True), (1, 0.1, False), (1, 0.3, True), (3, 0.5, False), (3, 1, True), (6, 20, False),
    ])
    async def test_quando(self, db, other_client, collaborator, quanti, ore_fa, riprova):
        from app.tasks.reminders import _da_riprovare
        a = await _visita(db, other_client, collaborator, -1, AppointmentStatus.confirmed)
        await self._falliti(db, a, quanti, ore_fa)
        assert await _da_riprovare(db, a) is riprova
        assert a.reminder_sent is (quanti == 6)

    async def test_spostato_si_ricomincia(self, db, other_client, collaborator):
        from app.tasks.reminders import _da_riprovare
        a = await _visita(db, other_client, collaborator, -1, AppointmentStatus.confirmed)
        await self._falliti(db, a, 6, 5)
        await self._falliti(db, a, 1, 1, tipo="spostamento")
        assert await _da_riprovare(db, a) is True


class TestChat:
    async def _conversazione(self, db, quanti):
        c = Conversation(phone="+393330001111", unread_count=0)
        db.add(c)
        await db.flush()
        db.add_all(ChatMessage(conversation_id=c.id, direction=MessageDirection.inbound, body=f"m{i}")
                   for i in range(quanti))
        await db.commit()
        return c

    async def test_l_elenco_legge_solo_l_ultimo(self, client, db, admin_tokens):
        from sqlalchemy import Engine
        await self._conversazione(db, 30)
        righe = []

        def conta(conn, cursor, statement, *a):
            if "chat_messages" in statement:
                righe.append(cursor.rowcount)
        event.listen(Engine, "after_cursor_execute", conta)
        try:
            r = await client.get("/api/admin/chat/conversations", headers=auth(admin_tokens))
        finally:
            event.remove(Engine, "after_cursor_execute", conta)
        assert r.json()[0]["last_message_preview"] == "m29"
        assert righe == [1]

    async def test_i_messaggi_vecchi_a_pagine(self, client, db, admin_tokens):
        c = await self._conversazione(db, 130)
        url = f"/api/admin/chat/conversations/{c.id}"
        r = (await client.get(url, headers=auth(admin_tokens))).json()
        assert (r["messages"][0]["body"], r["messages"][-1]["body"], r["altri_messaggi"]) == ("m30", "m129", True)
        r = (await client.get(url, params={"prima_di": r["messages"][0]["id"]}, headers=auth(admin_tokens))).json()
        assert (len(r["messages"]), r["messages"][-1]["body"], r["altri_messaggi"]) == (30, "m29", False)

    async def test_eliminare_porta_via_anche_le_risposte_nel_registro(self, client, db, admin_tokens):
        c = await self._conversazione(db, 2)
        for tipo, numero in (("risposta_chat", c.phone), ("risposta_chat", "+39999"), ("conferma", c.phone)):
            db.add(RegistroMessaggio(canale="whatsapp", tipo=tipo, destinatario=numero, stato="inviato", testo="x"))
        await db.commit()
        r = await client.delete(f"/api/admin/chat/conversations/{c.id}", headers=auth(admin_tokens))
        assert r.status_code == 204
        restano = (await db.execute(select(RegistroMessaggio.tipo, RegistroMessaggio.destinatario))).all()
        assert {tuple(x) for x in restano} == {("risposta_chat", "+39999"), ("conferma", c.phone)}
        assert (await db.execute(select(ChatMessage.id))).first() is None

    @pytest.mark.parametrize("campi,atteso", [
        ({"Latitude": "40.7", "Longitude": "14.8", "Label": "Casa"}, "📍 Posizione: Casa https://maps.google.com/?q=40.7,14.8"),
        ({"Latitude": "javascript:", "Longitude": "1"}, "non si può vedere"),
        ({}, "non si può vedere"),
    ])
    async def test_un_messaggio_senza_testo_lascia_una_traccia(self, client, db, monkeypatch, campi, atteso):
        import app.api.public.whatsapp as rotta
        monkeypatch.setattr(rotta, "is_valid_twilio_request", lambda *a: True)
        r = await client.post("/api/public/whatsapp/webhook", data={
            "From": "whatsapp:+393330001111", "MessageSid": "SM1", "Body": "", **campi})
        assert r.status_code == 200
        assert atteso in (await db.execute(select(ChatMessage.body))).scalar_one()


class TestCompleanni:
    async def _giro(self, monkeypatch, oggi, manda=True):
        import app.utils.tempo as tempo
        from app.tasks.reminders import _async_send_birthday_greetings
        from app.utils import notifications
        a_chi = []

        async def finta(db, c):
            a_chi.append(c.first_name)
            return manda
        monkeypatch.setattr(tempo, "oggi_salone", lambda: oggi)
        monkeypatch.setattr(notifications, "notify_birthday", finta)
        await _async_send_birthday_greetings()
        return a_chi

    async def test_il_29_febbraio(self, db, monkeypatch, compiti_nel_db_di_test):
        db.add(Client(first_name="Bisestile", last_name="T", birth_date=date(1992, 2, 29), email="b@nsh-test.it"))
        await db.commit()
        assert await self._giro(monkeypatch, date(2027, 2, 28)) == ["Bisestile"]
        assert await self._giro(monkeypatch, date(2028, 2, 28)) == []
        assert await self._giro(monkeypatch, date(2028, 2, 29)) == ["Bisestile"]

    async def test_il_secondo_giro_non_ripete(self, db, monkeypatch, compiti_nel_db_di_test):
        db.add(Client(first_name="Maria", last_name="T", birth_date=date(1990, 5, 3), email="m@nsh-test.it"))
        await db.commit()
        oggi = date(2027, 5, 3)
        assert await self._giro(monkeypatch, oggi, manda=False) == ["Maria"]
        assert await self._giro(monkeypatch, oggi) == ["Maria"]
        assert await self._giro(monkeypatch, oggi) == []
        assert await self._giro(monkeypatch, date(2028, 5, 3)) == ["Maria"]


async def test_l_esito_di_un_email_arrivato_troppo_presto(client, db, monkeypatch):
    import app.api.public.email_stato as rotta
    monkeypatch.setattr(rotta.settings, "BREVO_WEBHOOK_TOKEN", "x")

    async def intanto(_secondi):
        db.add(RegistroMessaggio(canale="email", tipo="conferma", destinatario="a@b.it", stato="inviato", id_fornitore="<1@brevo>"))
        await db.commit()
    monkeypatch.setattr(rotta.asyncio, "sleep", intanto)
    r = await client.post("/api/public/email/stato", headers={"Authorization": "Bearer x"},
                          json={"event": "hard_bounce", "message-id": "<1@brevo>"})
    assert r.status_code == 204
    db.expire_all()
    assert (await db.execute(select(RegistroMessaggio.stato))).scalar_one() == "non_consegnato"


class TestRegistrazioniAbbandonate:
    async def _account(self, db, nome, giorni_fa, *, email_ok=False, tel_ok=False, scheda_giorni_fa=None):
        quando = ADESSO - timedelta(days=giorni_fa)
        a = ClientAccount(email=f"{nome}@nsh-test.it", password_hash="x", email_verified=email_ok,
                          phone_verified=tel_ok, created_at=quando)
        db.add(a)
        await db.flush()
        c = Client(first_name=nome, last_name="T", account_id=a.id, created_at=(
            quando if scheda_giorni_fa is None else ADESSO - timedelta(days=scheda_giorni_fa)))
        db.add(c)
        await db.commit()
        return c

    async def test_cosa_va_e_cosa_resta(self, db, collaborator):
        await self._account(db, "abbandonata", 40)
        await self._account(db, "recente", 5)
        await self._account(db, "finita", 400, email_ok=True, tel_ok=True)
        # Il salone aveva preso un appuntamento sulla scheda della registrazione.
        prenotata = await self._account(db, "prenotata", 40)
        await _visita(db, prenotata, collaborator, 1)
        # La scheda del salone, adottata confermando l'email.
        await self._account(db, "delsalone", 40, email_ok=True, scheda_giorni_fa=200)
        db.add_all([GuestPhoneCode(phone="+391", created_at=ADESSO - timedelta(days=60)),
                    GuestPhoneCode(phone="+392", created_at=ADESSO - timedelta(days=60), last_sent_at=ADESSO)])
        await db.commit()

        assert await registrazioni_abbandonate.pulisci(db) == {
            "account_cancellati": 3, "schede_cancellate": 1, "righe_cancellate": 1}
        await db.commit()
        db.expire_all()
        schede = dict((await db.execute(select(Client.first_name, Client.account_id))).all())
        assert set(schede) == {"recente", "finita", "prenotata", "delsalone"}
        assert schede["prenotata"] is None and schede["delsalone"] is None
        assert schede["finita"] is not None and schede["recente"] is not None
