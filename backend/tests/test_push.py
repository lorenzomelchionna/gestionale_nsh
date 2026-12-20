"""Notifiche ai telefoni dello staff: chi le riceve, cosa c'è scritto, e che
un guasto di Expo o di un browser non fermi il resto."""
import asyncio
import base64
import json
from datetime import datetime, timedelta, timezone

import http_ece
import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from py_vapid import Vapid02
from sqlalchemy import func, select

from app.api.public.whatsapp import _trigger_message_push as TRIGGER_VERO
from app.config import settings
from app.models.chat import ChatMessage
from app.models.sessione_app import SessioneApp
from app.services import push
from app.tasks import reminders
from tests.conftest import ADMIN_PASSWORD, CLIENT_PASSWORD, COLLAB_PASSWORD, auth
from tests.test_app import entra, iscrivi

EXPO = "ExponentPushToken[aaaaaaaaaaaaaaaaaaaaaa]"
APPLE = "https://web.push.apple.com/QAbc-123"


def b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def punto(chiave) -> bytes:
    return chiave.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


TELEFONO = ec.generate_private_key(ec.SECP256R1())
SEGRETO = b"0123456789abcdef"
WEB = {"canale": "web", "indirizzo": APPLE,
       "chiavi": {"p256dh": b64(punto(TELEFONO)), "auth": b64(SEGRETO)}}


@pytest.fixture
def rete(monkeypatch):
    """Expo e i browser finti. `rete.risposte[url]` per cambiarne una."""
    class Rete:
        richieste: list[httpx.Request] = []
        risposte: dict = {}

        def rispondi(self, richiesta):
            self.richieste.append(richiesta)
            risposta = self.risposte.get(str(richiesta.url))
            if isinstance(risposta, Exception):
                raise risposta
            if risposta is not None:
                return risposta
            if str(richiesta.url) == push.EXPO_INVIO:
                n = len(json.loads(richiesta.content))
                return httpx.Response(200, json={"data": [
                    {"status": "ok", "id": f"r{i}"} for i in range(n)]})
            return httpx.Response(201)

    r = Rete()
    r.richieste, r.risposte = [], {}
    vero = httpx.AsyncClient
    monkeypatch.setattr(push.httpx, "AsyncClient", lambda **k: vero(
        transport=httpx.MockTransport(r.rispondi), **k))
    privata = ec.generate_private_key(ec.SECP256R1())
    monkeypatch.setattr(settings, "EXPO_ACCESS_TOKEN", "expo-di-prova")
    monkeypatch.setattr(settings, "VAPID_PRIVATE_KEY", b64(
        privata.private_numbers().private_value.to_bytes(32, "big")))
    monkeypatch.setattr(settings, "FRONTEND_URL", "https://www.newstylehair.it")
    return r


@pytest.fixture
async def telefono(client, admin_user):
    t = await entra(client, admin_user.email, ADMIN_PASSWORD)
    await iscrivi(client, t)
    return t


async def indirizzi(session_factory):
    async with session_factory() as s:
        return (await s.execute(
            select(SessioneApp.push_indirizzo).order_by(SessioneApp.id))).scalars().all()


class TestIscrizione:
    @pytest.mark.parametrize("indirizzo", [
        "http://web.push.apple.com/x",
        "https://localhost/x",
        "https://postgres.railway.internal:5432/x",
        "https://push.apple.com.evil.it/x",
        "https://evil.it/web.push.apple.com",
        "https://web.push.apple.com@evil.it/x",
        "https://web.push.apple.com:8080/x",
        "https://evil.it\\.push.apple.com/x",
        "https://web.push.apple.com/x\nHost: evil",
        "https://fcm.googleapis.com",
    ])
    async def test_solo_servizi_push_veri(self, client, telefono, indirizzo):
        r = await client.put("/api/app/push", headers=auth(telefono),
                             json={**WEB, "indirizzo": indirizzo})
        assert r.status_code == 422

    async def test_indirizzo_expo_inventato(self, client, telefono):
        r = await client.put("/api/app/push", headers=auth(telefono),
                             json={"canale": "expo", "indirizzo": "https://evil.it"})
        assert r.status_code == 422

    async def test_rientrare_sposta_l_indirizzo(self, client, session_factory, admin_user, telefono):
        await iscrivi(client, await entra(client, admin_user.email, ADMIN_PASSWORD))
        assert await indirizzi(session_factory) == [None, EXPO]

    async def test_chiudere_la_sessione_zittisce_il_telefono(self, client, session_factory, telefono):
        await client.post("/api/app/auth/logout", headers=auth(telefono))
        assert await indirizzi(session_factory) == [None]

    async def test_stesso_telefono_due_volte_insieme(
        self, client, session_factory, admin_user, telefono
    ):
        altri = [await entra(client, admin_user.email, ADMIN_PASSWORD) for _ in range(4)]
        await asyncio.gather(*(iscrivi(client, t) for t in altri))
        assert [i for i in await indirizzi(session_factory) if i] == [EXPO]

    async def test_disiscriversi(self, client, session_factory, telefono):
        assert (await client.delete("/api/app/push", headers=auth(telefono))).status_code == 204
        assert await indirizzi(session_factory) == [None]


class TestInvio:
    async def test_expo(self, db, telefono, rete):
        ricevute = await push.avvisa_staff(db, "messaggio", 7)
        [r] = rete.richieste
        assert r.headers["authorization"] == "Bearer expo-di-prova"
        [m] = json.loads(r.content)
        assert m["to"] == EXPO and m["data"] == {"tipo": "messaggio", "id": 7}
        assert list(ricevute) == ["r0"]

    async def test_web_si_decifra_e_la_firma_regge(self, client, db, admin_user, rete):
        t = await entra(client, admin_user.email, ADMIN_PASSWORD, "web")
        await iscrivi(client, t, WEB)
        await push.avvisa_staff(db, "prenotazione", 3)
        [r] = rete.richieste
        chiaro = json.loads(http_ece.decrypt(
            r.content, private_key=TELEFONO, auth_secret=SEGRETO, version="aes128gcm"))
        assert chiaro["title"] == "Nuova prenotazione"
        assert chiaro["data"] == {"tipo": "prenotazione", "id": 3}
        assert Vapid02.verify(r.headers["authorization"])
        corpo = r.headers["authorization"].split("t=")[1].split(".")[1]
        firma = json.loads(base64.urlsafe_b64decode(corpo + "=="))
        assert firma["aud"] == "https://web.push.apple.com"
        assert firma["sub"] == "https://www.newstylehair.it"

    async def test_solo_staff_con_sessione_aperta(
        self, client, db, client_account, collaborator_user, telefono, rete
    ):
        cliente = await entra(client, client_account.email, CLIENT_PASSWORD)
        await iscrivi(client, cliente, {"canale": "expo", "indirizzo": "ExponentPushToken[cliente]"})
        collab = await entra(client, collaborator_user.email, COLLAB_PASSWORD)
        await iscrivi(client, collab, {"canale": "expo", "indirizzo": "ExponentPushToken[collab]"})
        collaborator_user.is_active = False
        await db.commit()
        await push.avvisa_staff(db, "messaggio", 1)
        assert [m["to"] for m in json.loads(rete.richieste[0].content)] == [EXPO]

    async def test_canale_senza_chiavi_spento(self, db, telefono, rete, monkeypatch):
        monkeypatch.setattr(settings, "EXPO_ACCESS_TOKEN", "")
        assert await push.avvisa_staff(db, "messaggio", 1) == {}
        assert rete.richieste == []

    def test_i_testi_non_hanno_posto_per_un_nome(self):
        for titolo, testo in push.TESTI.values():
            assert "{" not in titolo + testo and "%" not in titolo + testo


class TestGuasti:
    async def test_telefono_sparito_expo(self, db, session_factory, telefono, rete):
        rete.risposte[push.EXPO_INVIO] = httpx.Response(200, json={"data": [
            {"status": "error", "message": EXPO, "details": {"error": "DeviceNotRegistered"}}]})
        assert await push.avvisa_staff(db, "messaggio", 1) == {}
        assert await indirizzi(session_factory) == [None]

    async def test_telefono_sparito_nella_ricevuta(self, db, session_factory, telefono, rete):
        rete.risposte[push.EXPO_RICEVUTE] = httpx.Response(200, json={"data": {
            "r0": {"status": "error", "details": {"error": "DeviceNotRegistered"}}}})
        adesso = datetime.now(timezone.utc)
        # Reiscritto dopo l'invio: l'indirizzo è nuovo e resta.
        await push.controlla_ricevute(db, {"r0": 1}, adesso - timedelta(hours=1))
        assert await indirizzi(session_factory) == [EXPO]
        await push.controlla_ricevute(db, {"r0": 1}, adesso)
        assert await indirizzi(session_factory) == [None]

    @pytest.mark.parametrize(("stato", "resta"), [(410, None), (404, None), (500, APPLE), (403, APPLE)])
    async def test_web(self, client, db, session_factory, admin_user, rete, stato, resta):
        t = await entra(client, admin_user.email, ADMIN_PASSWORD, "web")
        await iscrivi(client, t, WEB)
        rete.risposte[APPLE] = httpx.Response(stato)
        await push.avvisa_staff(db, "messaggio", 1)
        assert await indirizzi(session_factory) == [resta]

    async def test_expo_giu_non_ferma_il_web_e_i_log_non_dicono_l_indirizzo(
        self, client, db, admin_user, telefono, rete, caplog
    ):
        t = await entra(client, admin_user.email, ADMIN_PASSWORD, "web")
        await iscrivi(client, t, WEB)
        rete.risposte[push.EXPO_INVIO] = httpx.ConnectError("giù")
        rete.risposte[APPLE] = httpx.ConnectError(f"giù {APPLE}")
        with caplog.at_level("INFO", logger="nsh.notifiche"):
            assert await push.avvisa_staff(db, "messaggio", 1) == {}
        assert len(rete.richieste) == 2
        assert APPLE not in caplog.text and EXPO not in caplog.text

    async def test_sessione_scaduta(self, db, telefono, rete):
        s = (await db.execute(select(SessioneApp))).scalar_one()
        s.scade_il = datetime.now(timezone.utc) - timedelta(seconds=1)
        await db.commit()
        assert not await push.staff_iscritto(db)
        await push.avvisa_staff(db, "messaggio", 1)
        assert rete.richieste == []

    async def test_non_segue_i_reindirizzamenti(self, client, db, admin_user, rete):
        t = await entra(client, admin_user.email, ADMIN_PASSWORD, "web")
        await iscrivi(client, t, WEB)
        rete.risposte[APPLE] = httpx.Response(307, headers={"location": "http://postgres.railway.internal/"})
        await push.avvisa_staff(db, "messaggio", 1)
        assert [str(r.url) for r in rete.richieste] == [APPLE]

    def test_un_errore_non_ferma_le_email(self, monkeypatch, rete):
        fatte = []

        def esplode(*_):
            raise RuntimeError

        async def email(i, *_):
            fatte.append(i)

        monkeypatch.setattr(reminders.push_staff, "delay", esplode)
        monkeypatch.setattr(reminders, "_async_notify_new_booking", email)
        monkeypatch.setattr(reminders, "_async_notify_change_request", email)
        monkeypatch.setattr(reminders, "_async_notify_client_cancellation", email)
        reminders.notify_new_booking(1)
        reminders.notify_change_request(2)
        reminders.notify_client_cancellation(3)
        assert fatte == [1, 2, 3]


class TestWorker:
    """I compiti veri, come li esegue il worker: in un thread, col loro loop."""

    async def test_dalla_coda_al_telefono_e_ritorno(
        self, session_factory, telefono, rete, monkeypatch
    ):
        accodate = []
        monkeypatch.setattr(reminders.controlla_ricevute_push, "apply_async",
                            lambda **k: accodate.append(k))
        await asyncio.to_thread(reminders.push_staff, "messaggio", 7)
        assert json.loads(rete.richieste[0].content)[0]["to"] == EXPO
        [compito] = accodate
        assert compito["countdown"] == 15 * 60

        rete.risposte[push.EXPO_RICEVUTE] = httpx.Response(200, json={"data": {
            "r0": {"status": "error", "details": {"error": "DeviceNotRegistered"}}}})
        # Da Redis gli argomenti tornano come JSON.
        args = json.loads(json.dumps(compito["args"]))
        await asyncio.to_thread(reminders.controlla_ricevute_push, *args)
        assert await indirizzi(session_factory) == [None]

    @pytest.mark.parametrize(("compito", "tipo"), [
        (reminders.notify_new_booking, "prenotazione"),
        (reminders.notify_change_request, "modifica"),
        (reminders.notify_client_cancellation, "annullamento"),
    ])
    async def test_ogni_avviso_ha_il_suo_testo(self, engine, rete, monkeypatch, compito, tipo):
        accodati = []
        monkeypatch.setattr(reminders.push_staff, "delay", lambda *a: accodati.append(a))
        await asyncio.to_thread(compito, 5)  # l'appuntamento non c'è: conta l'accodamento
        assert accodati == [(tipo, 5)] and tipo in push.TESTI

    def test_senza_chiavi_non_si_accoda(self, monkeypatch):
        monkeypatch.setattr(settings, "EXPO_ACCESS_TOKEN", "")
        monkeypatch.setattr(settings, "VAPID_PRIVATE_KEY", "")
        monkeypatch.setattr(reminders.push_staff, "delay", lambda *a: pytest.fail("accodato"))
        reminders._accoda_avviso("messaggio", 1)

    def test_i_risultati_restano_spenti(self):
        """Con Redis giù il canale dei risultati blocca `.delay()` per minuti."""
        assert reminders.celery_app.conf.task_ignore_result is True


class TestNienteIndirizziFuori:
    @pytest.mark.parametrize("indirizzo", [
        APPLE, EXPO, "https://fcm.googleapis.com/fcm/send/abc:SEGRETO",
        "https://updates.push.services.mozilla.com/wpush/v2/SEGRETO",
        "https://db5p.notify.windows.com/w/?token=SEGRETO",
    ])
    def test_log_e_sentry(self, indirizzo):
        from app.logging_config import ripulisci_testo
        from app.osservabilita import prepara_breadcrumb
        parte = "QAbc-123" if indirizzo == APPLE else "aaaa" if indirizzo == EXPO else "SEGRETO"
        assert parte not in ripulisci_testo(f"Key (push_indirizzo)=({indirizzo}) already exists.")
        assert parte not in str(prepara_breadcrumb(
            {"category": "httplib", "data": {"url": indirizzo, "method": "POST"}}))

    def test_gli_errori_sql_non_riportano_i_valori(self):
        from app.database import create_task_session_factory, engine
        assert engine.sync_engine.hide_parameters
        assert create_task_session_factory()[0].sync_engine.hide_parameters


class TestWebhook:
    @pytest.fixture
    def trigger_vero(self):
        return TRIGGER_VERO

    @pytest.fixture
    def avvisi(self, monkeypatch):
        import app.api.public.whatsapp as wa
        fatti = []
        monkeypatch.setattr(wa, "is_valid_twilio_request", lambda *_: True)
        monkeypatch.setattr(wa, "_trigger_message_push", fatti.append)
        return fatti

    async def _scrive(self, client, sid="SM1"):
        r = await client.post("/api/public/whatsapp/webhook", data={
            "From": "whatsapp:+393330000009", "Body": "ciao", "MessageSid": sid})
        assert r.status_code == 200

    async def test_un_avviso_per_messaggio(self, client, telefono, avvisi):
        await self._scrive(client)
        await self._scrive(client)  # Twilio ritenta lo stesso
        assert len(avvisi) == 1

    async def test_coda_giu_twilio_ha_il_suo_200_e_il_messaggio_resta(
        self, client, db, telefono, avvisi, monkeypatch
    ):
        import app.api.public.whatsapp as wa
        salvati = []

        def esplode(_):
            raise ConnectionError

        vera = wa._avvisa_staff

        async def guarda(sessione, i):
            # Già in tabella per chi guarda da fuori, prima dell'avviso.
            salvati.append((await db.execute(select(func.count(ChatMessage.id)))).scalar_one())
            await vera(sessione, i)

        monkeypatch.setattr(wa, "_trigger_message_push", esplode)
        monkeypatch.setattr(wa, "_avvisa_staff", guarda)
        await self._scrive(client)
        assert salvati == [1]

    async def test_accoda_il_compito_giusto(self, monkeypatch, trigger_vero):
        accodati = []
        monkeypatch.setattr(reminders.push_staff, "delay", lambda *a: accodati.append(a))
        trigger_vero(4)
        assert accodati == [("messaggio", 4)] and "messaggio" in push.TESTI

    async def test_senza_telefoni_la_coda_non_si_tocca(self, client, avvisi):
        await self._scrive(client)
        assert avvisi == []
