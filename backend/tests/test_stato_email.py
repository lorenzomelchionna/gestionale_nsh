"""Stato delle email nel registro, dal webhook di Brevo.

Quello che i test tengono fermo:
  - senza il segreto giusto nell'header `Authorization` non cambia niente
    (401), e senza segreto configurato il webhook non esiste (404);
  - consegnata → «consegnato»; rimbalzo, indirizzo non valido, bloccata →
    «non consegnato» col motivo in parole;
  - lo stato va solo avanti;
  - il `messageId` si trova con o senza parentesi angolari;
  - aperture, clic, rinvii: ignorati, ma con 204 (Brevo non deve ritentare);
  - anche gli elenchi («batched») funzionano.
"""
import logging

import pytest

from app.config import settings
from app.models.registro_messaggi import RegistroMessaggio

STATO = "/api/public/email/stato"
SEGRETO = "segreto-di-prova-del-webhook"
GIUSTO = {"Authorization": f"Bearer {SEGRETO}"}


@pytest.fixture(autouse=True)
def segreto(monkeypatch):
    monkeypatch.setattr(settings, "BREVO_WEBHOOK_TOKEN", SEGRETO)


async def _riga(db, id_fornitore="<abc.123@smtp-relay.mailin.fr>", **campi) -> RegistroMessaggio:
    r = RegistroMessaggio(**{
        "canale": "email", "tipo": "conferma", "destinatario": "cliente@example.com",
        "stato": "inviato", "id_fornitore": id_fornitore, **campi,
    })
    db.add(r)
    await db.commit()
    return r


def _evento(nome, mid="<abc.123@smtp-relay.mailin.fr>", **altro):
    return {"event": nome, "email": "cliente@example.com", "message-id": mid, **altro}


async def _stato(db, r):
    await db.refresh(r)
    return r.stato


class TestAccesso:
    async def test_senza_header_rifiutato(self, client, db):
        r = await _riga(db)
        resp = await client.post(STATO, json=_evento("delivered"))
        assert resp.status_code == 401
        assert await _stato(db, r) == "inviato"

    async def test_segreto_sbagliato_rifiutato(self, client, db):
        r = await _riga(db)
        resp = await client.post(STATO, json=_evento("delivered"),
                                 headers={"Authorization": "Bearer altro"})
        assert resp.status_code == 401
        assert await _stato(db, r) == "inviato"

    async def test_segreto_come_basic_rifiutato(self, client, db):
        await _riga(db)
        resp = await client.post(STATO, json=_evento("delivered"),
                                 headers={"Authorization": f"Basic {SEGRETO}"})
        assert resp.status_code == 401

    async def test_senza_segreto_configurato_non_esiste(self, client, db, monkeypatch):
        monkeypatch.setattr(settings, "BREVO_WEBHOOK_TOKEN", "")
        r = await _riga(db)
        # Nemmeno un header vuoto deve combaciare con un segreto vuoto.
        resp = await client.post(STATO, json=_evento("delivered"),
                                 headers={"Authorization": "Bearer "})
        assert resp.status_code == 404
        assert await _stato(db, r) == "inviato"

    async def test_rifiuto_nel_log_senza_segreto(self, client, caplog):
        with caplog.at_level(logging.WARNING):
            await client.post(STATO, json=_evento("delivered"),
                              headers={"Authorization": "Bearer tentativo-sbagliato"})
        assert "webhook_non_autorizzato" in caplog.text
        assert "tentativo-sbagliato" not in caplog.text

    async def test_corpo_enorme_rifiutato(self, client):
        resp = await client.post(STATO, content=b"[" + b" " * (300 * 1024) + b"]",
                                 headers={**GIUSTO, "Content-Type": "application/json"})
        assert resp.status_code == 413

    async def test_corpo_non_json(self, client):
        resp = await client.post(STATO, content=b"non json",
                                 headers={**GIUSTO, "Content-Type": "application/json"})
        assert resp.status_code == 400


class TestStati:
    async def test_consegnata(self, client, db):
        r = await _riga(db)
        resp = await client.post(STATO, json=_evento("delivered"), headers=GIUSTO)
        assert resp.status_code == 204
        assert await _stato(db, r) == "consegnato"
        assert r.stato_aggiornato_il is not None

    @pytest.mark.parametrize("nome, parole", [
        ("hard_bounce", "Indirizzo inesistente"),
        ("invalid_email", "non valido"),
        ("blocked", "Bloccata"),
        ("error", "Errore di Brevo"),
    ])
    async def test_non_consegnata_col_motivo(self, client, db, nome, parole):
        r = await _riga(db)
        await client.post(STATO, json=_evento(nome, reason="550 5.1.1 user unknown"), headers=GIUSTO)
        assert await _stato(db, r) == "non_consegnato"
        assert parole in r.errore
        assert "550 5.1.1 user unknown" in r.errore

    async def test_non_torna_indietro(self, client, db):
        r = await _riga(db)
        await client.post(STATO, json=_evento("hard_bounce"), headers=GIUSTO)
        await client.post(STATO, json=_evento("delivered"), headers=GIUSTO)
        assert await _stato(db, r) == "non_consegnato"

    async def test_message_id_senza_parentesi(self, client, db):
        r = await _riga(db)
        await client.post(STATO, json=_evento("delivered", mid="abc.123@smtp-relay.mailin.fr"),
                          headers=GIUSTO)
        assert await _stato(db, r) == "consegnato"

    async def test_salvato_senza_parentesi_trovato_con(self, client, db):
        r = await _riga(db, id_fornitore="xyz@relay.test")
        await client.post(STATO, json=_evento("delivered", mid="<xyz@relay.test>"), headers=GIUSTO)
        assert await _stato(db, r) == "consegnato"

    @pytest.mark.parametrize("nome", [
        "request", "opened", "unique_opened", "click", "proxy_open",
        "soft_bounce", "deferred", "spam", "unsubscribed", "inventato",
    ])
    async def test_eventi_ignorati(self, client, db, nome):
        r = await _riga(db)
        resp = await client.post(STATO, json=_evento(nome), headers=GIUSTO)
        assert resp.status_code == 204
        assert await _stato(db, r) == "inviato"

    async def test_messaggio_sconosciuto_204(self, client):
        resp = await client.post(STATO, json=_evento("delivered", mid="<nessuno@x>"), headers=GIUSTO)
        assert resp.status_code == 204

    @pytest.mark.parametrize("corpo", [
        {"event": "delivered"},                       # senza message-id
        {"event": "delivered", "message-id": 42},     # tipo sbagliato
        {"event": "delivered", "message-id": "  "},
        "stringa",
        [1, None, "x"],
    ])
    async def test_eventi_malformati_non_rompono(self, client, corpo):
        resp = await client.post(STATO, json=corpo, headers=GIUSTO)
        assert resp.status_code == 204

    async def test_non_tocca_un_whatsapp(self, client, db):
        """Un id di Brevo non deve poter cambiare una riga che non è sua."""
        r = await _riga(db, id_fornitore="SM123", canale="whatsapp")
        await client.post(STATO, json=_evento("delivered", mid="SM123"), headers=GIUSTO)
        assert await _stato(db, r) == "inviato"


class TestElenco:
    async def test_batched(self, client, db):
        a = await _riga(db, id_fornitore="<a@x>")
        b = await _riga(db, id_fornitore="<b@x>")
        resp = await client.post(STATO, json=[
            _evento("delivered", mid="<a@x>"),
            _evento("hard_bounce", mid="<b@x>"),
            _evento("opened", mid="<a@x>"),
        ], headers=GIUSTO)
        assert resp.status_code == 204
        assert await _stato(db, a) == "consegnato"
        assert await _stato(db, b) == "non_consegnato"
