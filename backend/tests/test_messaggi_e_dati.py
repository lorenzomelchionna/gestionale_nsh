"""Sesto giro della revisione del 2026-12-22: testi WhatsApp, chat, dati nei
log, esportazione Excel."""
import asyncio
from datetime import date, datetime, timedelta, timezone
from io import BytesIO
from types import SimpleNamespace

import pytest
from openpyxl import load_workbook
from sqlalchemy import func, select
from sqlalchemy.exc import DBAPIError

from app.config import settings
from app.logging_config import FiltroSegreti, ripulisci_testo
from app.models.appointment import AppointmentStatus
from app.models.chat import ChatMessage, Conversation, MessageDirection, MessageStatus
from app.models.client import Client
from app.models.registro_messaggi import RegistroMessaggio
from app.services.chat import record_inbound
from app.services.esporta import foglio_appuntamenti
from app.utils import whatsapp
from app.utils.twilio_webhook import expected_signature
from tests.conftest import auth

CONFIG = "/api/admin/settings/booking"
STATO = "/api/public/whatsapp/stato"
NUMERO = "+393331234567"


class TestGraffe:
    @pytest.mark.parametrize("testo", ["Ciao {nome!", "Ciao {}", "Ciao {0}", "{nome.x}", "{cognome}", "}", "{{nome}}"])
    async def test_non_si_salva(self, client, admin_tokens, booking_config, testo):
        r = await client.put(CONFIG, headers=auth(admin_tokens), json={"whatsapp_booking_message": testo})
        assert r.status_code == 422
        # Se c'è già, parte il testo predefinito.
        valori = dict(nome="Giulia", data="1", ora="2", collaboratore="Sofia")
        assert whatsapp._render(testo, "Ciao {nome}", **valori) == "Ciao Giulia"

    async def test_quello_giusto_si_salva_e_parte(self, client, admin_tokens, booking_config):
        testo = "Ciao {nome}, {data} {ora} con {collaboratore} :-)"
        r = await client.put(CONFIG, headers=auth(admin_tokens), json={"whatsapp_reminder_message": testo})
        assert r.status_code == 200
        # Un nome con le graffe resta un nome.
        assert whatsapp._render(testo, "", nome="{ora}", data="1/2", ora="10:00", collaboratore="Sofia") \
            == "Ciao {ora}, 1/2 10:00 con Sofia :-)"


async def test_senza_canale_in_produzione_e_un_errore(monkeypatch, engine):
    """Altrimenti il promemoria risulta mandato e non riparte più."""
    monkeypatch.setattr(settings, "APP_ENV", "production")
    monkeypatch.setattr(settings, "TWILIO_ACCOUNT_SID", "")
    with pytest.raises(RuntimeError):
        await whatsapp.send_whatsapp(NUMERO, "ciao")


class TestChat:
    async def _arriva(self, session_factory, sid):
        async with session_factory() as s:
            m = await record_inbound(s, from_phone=NUMERO, body=sid, provider_sid=sid)
            await s.commit()
            return m

    async def test_primi_messaggi_insieme(self, db, session_factory):
        await asyncio.gather(*(self._arriva(session_factory, f"SM{i}") for i in range(5)))
        conv = (await db.execute(select(Conversation))).scalar_one()
        assert conv.unread_count == 5
        assert (await db.execute(select(func.count(ChatMessage.id)))).scalar() == 5

    async def test_lo_stesso_messaggio_ripetuto_insieme(self, db, session_factory):
        esiti = await asyncio.gather(*(self._arriva(session_factory, "SM1") for _ in range(3)))
        assert sum(m is not None for m in esiti) == 1
        assert (await db.execute(select(Conversation.unread_count))).scalar_one() == 1

    @pytest.fixture
    def twilio(self, monkeypatch):
        monkeypatch.setattr(settings, "TWILIO_AUTH_TOKEN", "prova")
        from app.api.public import whatsapp as rotta
        monkeypatch.setattr(rotta, "ATTESA_SALVATAGGIO", 0.5)

    async def _esito(self, client, stato, codice=None):
        dati = {"MessageSid": "SMx", "MessageStatus": stato, **({"ErrorCode": codice} if codice else {})}
        r = await client.post(STATO, data=dati, headers={
            "X-Twilio-Signature": expected_signature(f"http://test{STATO}", dati, "prova")})
        assert r.status_code == 204

    async def _risposta(self, db):
        conv = Conversation(phone=NUMERO)
        db.add(conv)
        await db.flush()
        m = ChatMessage(conversation_id=conv.id, direction=MessageDirection.outbound, body="ciao",
                        status=MessageStatus.sent, provider_sid="SMx")
        db.add(m)
        await db.commit()
        return m

    def _registro(self):
        return RegistroMessaggio(canale="whatsapp", tipo="risposta_chat", destinatario=NUMERO,
                                 stato="inviato", id_fornitore="SMx")

    async def test_non_consegnata_si_vede_in_chat(self, client, db, twilio):
        db.add(self._registro())
        m = await self._risposta(db)
        await self._esito(client, "delivered")
        await db.refresh(m)
        assert m.status == MessageStatus.sent
        await self._esito(client, "undelivered", "63016")
        await db.refresh(m)
        assert m.status == MessageStatus.failed and m.error.startswith("63016: Fuori")

    async def test_l_esito_arriva_prima_del_messaggio(self, client, db, twilio):
        db.add(self._registro())
        await db.commit()
        esito = asyncio.create_task(self._esito(client, "failed", "63024"))
        await asyncio.sleep(0.2)
        m = await self._risposta(db)
        await esito
        await db.refresh(m)
        assert m.status == MessageStatus.failed

    async def test_risposta_troppo_lunga(self, client, db, collab_tokens):
        m = await self._risposta(db)
        r = await client.post(f"/api/admin/chat/conversations/{m.conversation_id}/reply",
                              headers=auth(collab_tokens), json={"body": "a" * 1601})
        assert r.status_code == 422


class TestDatiNeiLog:
    async def test_l_errore_di_postgres_non_porta_la_riga(self, db):
        from sqlalchemy import text
        with pytest.raises(DBAPIError) as e:
            await db.execute(text(
                "INSERT INTO clients (first_name, notes, is_active) "
                "VALUES ('Giulietta', E'allergica al nichel\nincinta', true)"))
        import traceback
        intero = "".join(traceback.format_exception(e.value))
        assert "allergica" in intero.replace("INSERT INTO", ""), "il test non prova niente"
        # La query di prova ha i valori dentro: si guarda solo il messaggio.
        pulito = ripulisci_testo(str(e.value.orig) + "\n[SQL: INSERT …]")
        for dato in ("Giulietta", "allergica", "incinta"):
            assert dato not in pulito
        assert "null value in column" in pulito and "[SQL: INSERT …]" in pulito

    async def test_valore_del_tipo_sbagliato(self):
        t = "invalid input for query argument $3: 'allergica al nichel' (expected int)"
        assert "allergica" not in ripulisci_testo(t)

    async def test_due_errori_uno_dentro_l_altro(self):
        uno = "null value\nDETAIL:  Failing row contains (1, Anna).\n\nThe above exception was the direct cause\n"
        pulito = ripulisci_testo(uno + uno + "fine")
        assert "Anna" not in pulito and pulito.count("null value") == 2 and pulito.count("above") == 2

    async def test_gli_argomenti_dei_compiti(self):
        """Celery li scrive a ogni consegna: qui c'è l'indirizzo dello staff."""
        import logging
        riga = logging.LogRecord("celery", 20, "", 0, "ricevuto", (), None)
        riga.data = {"kwargs": "{'solo_a': ['flavia.prova@example.com']}", "elenco": ["flavia.prova@example.com"]}
        FiltroSegreti().filter(riga)
        assert "flavia.prova" not in str(riga.data) and "@example.com" in str(riga.data)

    async def test_un_vuoto_su_un_dato_obbligatorio(self, client, db, admin_tokens, other_client, service):
        for url, dati in (
            (f"/api/admin/clients/{other_client.id}", {"first_name": None}),
            (f"/api/admin/services/{service.id}", {"name": None}),
        ):
            r = await client.put(url, headers=auth(admin_tokens), json=dati)
            assert r.status_code == 422, r.text
        # Un vuoto dove si può resta permesso.
        r = await client.put(f"/api/admin/clients/{other_client.id}", headers=auth(admin_tokens),
                             json={"email": None, "notes": None})
        assert r.status_code == 200


class TestExcel:
    def _celle(self, **campi):
        inizio = datetime.now(timezone.utc)
        nota = campi.get("nota")
        a = SimpleNamespace(
            start_time=inizio, end_time=inizio + timedelta(minutes=30), collaborator=None,
            client=SimpleNamespace(first_name=campi.get("nome", "Anna"), last_name="Prova", phone="+39333"),
            appointment_services=[], status=AppointmentStatus.confirmed, notes=nota,
        )
        return list(load_workbook(BytesIO(foglio_appuntamenti([a], date.today(), date.today()))).active[2])

    def test_una_formula_resta_testo(self):
        celle = self._celle(nota='=HYPERLINK("http://x","apri")', nome="=1+1")
        for cella, atteso in ((celle[9], '=HYPERLINK("http://x","apri")'), (celle[5], "=1+1 Prova")):
            assert cella.data_type == "s" and cella.value == atteso and cella.quotePrefix

    def test_i_caratteri_di_controllo_si_tolgono(self):
        assert self._celle(nota="porta\x0b la\x1f foto\nalle 9")[9].value == "porta la foto\nalle 9"

    def test_la_data_resta_una_data(self):
        assert self._celle()[0].is_date


async def test_le_note_si_puliscono_entrando(client, db, admin_tokens):
    r = await client.post("/api/admin/clients", headers=auth(admin_tokens),
                          json={"first_name": "An\x00na", "last_name": "Prova", "notes": "a\x0bb\nc"})
    assert r.status_code == 201, r.text
    c = await db.get(Client, r.json()["id"])
    assert (c.first_name, c.notes) == ("Anna", "ab\nc")
