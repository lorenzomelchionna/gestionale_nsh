"""Un messaggio a molte clienti arriva una volta sola a ognuna.

L'invio girava dentro la richiesta web: se la connessione cadeva la pagina non
diceva niente, si ripremeva, e metà della clientela riceveva due messaggi.
"""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select, update

from app.models.client import Client
from app.models.invio_massa import InvioDestinatario, InvioMassa
from app.services import invii
from tests.conftest import auth

pytestmark = pytest.mark.asyncio

SEND = "/api/admin/messaging/send"
INVII = "/api/admin/messaging/invii"
CORPO = {"subject": "Sconto", "body": "Ciao {nome}", "filter": {"type": "all"}, "channel": "email"}


@pytest.fixture
async def clienti(db) -> list[Client]:
    righe = [
        Client(first_name=f"Cliente{i}", last_name="Test", email=f"c{i}@nsh-test.it", phone=f"+39340111000{i}")
        for i in range(3)
    ] + [Client(first_name="Senza", last_name="Recapiti")]
    db.add_all(righe)
    await db.commit()
    return righe


@pytest.fixture
def spediti(monkeypatch) -> list[tuple[int, str]]:
    """Le email che sarebbero partite. `rotta` è chi fa fallire l'invio."""
    import app.utils.email as email_util

    partite: list = []

    async def finta(client, subject, body):
        if client.first_name in getattr(finta, "rotte", ()):
            raise RuntimeError("Brevo non risponde")
        partite.append(client.id)

    monkeypatch.setattr(email_util, "send_custom_message", finta)
    partite_fn = finta
    partite_fn.partite = partite
    return partite_fn


async def _finisci(db, invio_id):
    giri = 0
    while await invii.lavora(db, invio_id, quanti=2):
        giri += 1
        assert giri < 20
    return giri


async def test_la_risposta_e_subito_e_il_worker_spedisce(client, db, admin_tokens, clienti, spediti):
    r = await client.post(SEND, headers=auth(admin_tokens), json=CORPO)
    assert r.status_code == 202, r.text
    corpo = r.json()
    assert (corpo["in_corso"], corpo["totale"], corpo["da_inviare"]) == (True, 4, 4)
    assert spediti.partite == []

    assert await _finisci(db, corpo["id"]) >= 1  # più di un gruppo
    assert sorted(spediti.partite) == [c.id for c in clienti[:3]]
    esito = (await client.get(INVII, headers=auth(admin_tokens))).json()[0]
    assert (esito["in_corso"], esito["inviati"], esito["email"], esito["saltati"], esito["errori"]) == (
        False, 3, 3, 1, 0,
    )


async def test_un_invio_fallito_non_e_una_cliente_senza_recapito(client, db, admin_tokens, clienti, spediti):
    spediti.rotte = ("Cliente1",)
    r = await client.post(SEND, headers=auth(admin_tokens), json=CORPO)
    await _finisci(db, r.json()["id"])
    esito = (await client.get(INVII, headers=auth(admin_tokens))).json()[0]
    assert (esito["inviati"], esito["saltati"], esito["errori"]) == (2, 1, 1)


async def test_interrotto_a_meta_riparte_da_chi_manca(client, db, admin_tokens, clienti, spediti):
    invio_id = (await client.post(SEND, headers=auth(admin_tokens), json=CORPO)).json()["id"]
    assert await invii.lavora(db, invio_id, quanti=1) is True
    # Il worker muore mentre sta spedendo alla seconda: non si sa se è partito.
    seconda = (await db.execute(
        select(InvioDestinatario).where(InvioDestinatario.client_id == clienti[1].id)
    )).scalar_one()
    seconda.stato = "in_invio"
    await db.commit()

    await _finisci(db, invio_id)
    assert spediti.partite == [clienti[0].id, clienti[2].id]  # nessuna due volte
    esito = (await client.get(INVII, headers=auth(admin_tokens))).json()[0]
    assert (esito["in_corso"], esito["incerti"]) == (False, 1)
    # Finito è finito.
    assert await invii.lavora(db, invio_id) is False
    assert len(spediti.partite) == 2


async def test_due_compiti_insieme_non_spediscono_doppio(
    client, db, session_factory, admin_tokens, clienti, spediti
):
    invio_id = (await client.post(SEND, headers=auth(admin_tokens), json=CORPO)).json()["id"]

    async def compito():
        async with session_factory() as s:
            while await invii.lavora(s, invio_id, quanti=1):
                pass
    await asyncio.gather(compito(), compito())
    assert sorted(spediti.partite) == [c.id for c in clienti[:3]]


class TestLoStessoDueVolte:
    async def test_va_confermato(self, client, db, admin_tokens, clienti):
        assert (await client.post(SEND, headers=auth(admin_tokens), json=CORPO)).status_code == 202
        r = await client.post(SEND, headers=auth(admin_tokens), json=CORPO)
        assert r.status_code == 409
        assert "già partito oggi" in r.json()["detail"]
        r = await client.post(SEND, headers=auth(admin_tokens), json={**CORPO, "ripeti": True})
        assert r.status_code == 202

    async def test_due_clic_insieme_ne_fanno_partire_uno(self, client, db, admin_tokens, clienti):
        risposte = await asyncio.gather(*(
            client.post(SEND, headers=auth(admin_tokens), json=CORPO) for _ in range(2)
        ))
        assert sorted(r.status_code for r in risposte) == [202, 409]

    async def test_un_altro_testo_o_un_altro_gruppo_passano(self, client, db, admin_tokens, clienti):
        # Le schede di oggi non sono «inattive»: queste ci sono da mesi.
        for c in clienti:
            c.created_at = datetime.now(timezone.utc) - timedelta(days=200)
        await db.commit()
        await client.post(SEND, headers=auth(admin_tokens), json=CORPO)
        for diverso in ({"body": "Altro"}, {"filter": {"type": "inactive", "inactive_days": 30}}):
            r = await client.post(SEND, headers=auth(admin_tokens), json={**CORPO, **diverso})
            assert r.status_code == 202, r.text

    async def test_il_giorno_dopo_passa(self, client, db, admin_tokens, clienti):
        await client.post(SEND, headers=auth(admin_tokens), json=CORPO)
        await db.execute(update(InvioMassa).values(creato_il=datetime.now(timezone.utc) - timedelta(hours=25)))
        await db.commit()
        assert (await client.post(SEND, headers=auth(admin_tokens), json=CORPO)).status_code == 202


async def test_chi_viene_eliminata_nel_frattempo_non_riceve(client, db, admin_tokens, clienti, spediti):
    invio_id = (await client.post(SEND, headers=auth(admin_tokens), json=CORPO)).json()["id"]
    await db.execute(update(Client).where(Client.id == clienti[0].id).values(is_active=False))
    await db.commit()
    db.expire_all()
    await _finisci(db, invio_id)
    assert spediti.partite == [clienti[1].id, clienti[2].id]


async def test_solo_quelli_fermi_vengono_ripresi(client, db, admin_tokens, clienti):
    invio_id = (await client.post(SEND, headers=auth(admin_tokens), json=CORPO)).json()["id"]
    assert await invii.fermi(db) == []
    dopo = datetime.now(timezone.utc) + invii.FERMO_DA + timedelta(minutes=1)
    assert await invii.fermi(db, dopo) == [invio_id]


async def test_l_anteprima_dice_quante_ne_raggiunge_il_canale(client, db, admin_tokens, clienti, booking_config):
    async def conta(canale):
        r = await client.post(
            "/api/admin/messaging/preview", headers=auth(admin_tokens), json={**CORPO, "channel": canale}
        )
        return tuple(r.json()[k] for k in ("count", "via_email", "via_whatsapp", "raggiungibili"))

    booking_config = await db.merge(booking_config)
    booking_config.whatsapp_enabled = False
    await db.commit()
    assert await conta("whatsapp") == (4, 0, 0, 0)  # spento nelle Impostazioni
    booking_config.whatsapp_enabled = True
    clienti[0].email = None
    await db.commit()
    assert await conta("email") == (4, 2, 0, 2)
    assert await conta("both") == (4, 2, 3, 3)


async def test_senza_testo_o_senza_nessuno_non_parte(client, db, admin_tokens, clienti):
    for sbagliato, stato in (
        ({"body": "  "}, 422), ({"subject": ""}, 422),
        ({"filter": {"type": "birthday_month"}}, 400),
    ):
        r = await client.post(SEND, headers=auth(admin_tokens), json={**CORPO, **sbagliato})
        assert r.status_code == stato, r.text


async def test_dopo_sei_mesi_spariscono(client, db, admin_tokens, clienti):
    await client.post(SEND, headers=auth(admin_tokens), json=CORPO)
    assert await invii.pulisci(db) == 0
    assert await invii.pulisci(db, datetime.now(timezone.utc) + timedelta(days=200)) == 1
    assert (await db.execute(select(InvioDestinatario))).first() is None


async def test_nome_sostituito_anche_nell_email(monkeypatch):
    import app.utils.email as email_util

    uscite = []

    async def finta(to, subject, html, **kw):
        uscite.append((subject, html))
    monkeypatch.setattr(email_util, "send_email", finta)
    cliente = Client(first_name="Ma<b>ria", last_name="Rossi", email="m@nsh-test.it")
    await email_util.send_custom_message(cliente, "Per {nome}", "Ciao {nome}, sconto")
    oggetto, html = uscite[0]
    assert "{nome}" not in oggetto + html
    assert "<b>" not in html  # il nome passa dalla protezione HTML
