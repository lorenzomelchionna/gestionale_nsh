"""Notifiche ai telefoni dello staff: chi le riceve, cosa c'è scritto, e che
un guasto di Expo o di un browser non fermi il resto."""
import base64
import json
from datetime import datetime, timedelta, timezone

import http_ece
import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from py_vapid import Vapid02
from sqlalchemy import select

from app.config import settings
from app.models.sessione_app import SessioneApp
from app.services import push
from app.tasks import reminders
from tests.conftest import ADMIN_PASSWORD, CLIENT_PASSWORD, COLLAB_PASSWORD, auth
from tests.test_app import entra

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


async def iscrivi(http, tokens, corpo=None):
    r = await http.put("/api/app/push", headers=auth(tokens),
                       json=corpo or {"canale": "expo", "indirizzo": EXPO})
    assert r.status_code == 204, r.text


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

    def test_un_errore_non_ferma_le_email(self, monkeypatch):
        fatte = []

        async def esplode(*_):
            raise RuntimeError

        async def email(i, *_):
            fatte.append(i)

        monkeypatch.setattr(reminders, "_async_push_staff", esplode)
        monkeypatch.setattr(reminders, "_async_notify_new_booking", email)
        monkeypatch.setattr(reminders, "_async_notify_change_request", email)
        monkeypatch.setattr(reminders, "_async_notify_client_cancellation", email)
        reminders.notify_new_booking(1)
        reminders.notify_change_request(2)
        reminders.notify_client_cancellation(3)
        assert fatte == [1, 2, 3]


class TestWebhook:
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

    async def test_senza_telefoni_la_coda_non_si_tocca(self, client, avvisi):
        await self._scrive(client)
        assert avvisi == []
