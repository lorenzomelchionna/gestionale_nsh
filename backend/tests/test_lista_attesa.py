"""La lista d'attesa: iscriversi dalle due parti, avvisare davvero, chiudersi da sola."""
import asyncio
from datetime import timedelta

import pytest
from sqlalchemy import select

from app.models.client import Client
from app.models.waitlist import WaitlistEntry, WaitlistStatus
from app.utils import email as email_util
from app.utils.tempo import oggi_salone
from tests.conftest import auth

pytestmark = pytest.mark.asyncio
ADMIN, PORTALE = "/api/admin/waitlist", "/api/public/waitlist"


@pytest.fixture
def email(monkeypatch):
    partite = []

    async def finta(to, oggetto, corpo, **k):
        partite.append((to, oggetto, corpo))
    monkeypatch.setattr(email_util, "send_email", finta)
    return partite


async def _iscrivi(client, tokens, cliente, service, **campi):
    return await client.post(ADMIN, params={"client_id": cliente.id},
                             json={"service_id": service.id, **campi}, headers=auth(tokens))


async def test_il_salone_iscrive_una_volta_sola(client, admin_tokens, other_client, service, collaborator):
    r = await _iscrivi(client, admin_tokens, other_client, service, collaborator_id=collaborator.id, notes="mattina")
    assert r.status_code == 201, r.text
    assert (r.json()["client_name"], r.json()["collaborator_name"], r.json()["client_phone"]) == (
        "Estranea Test", "Sofia Test", other_client.phone)
    r = await _iscrivi(client, admin_tokens, other_client, service)
    assert r.status_code == 409 and "Estranea" in r.json()["detail"]


async def test_dal_portale(client, db, client_tokens, service, hidden_collaborator):
    h = auth(client_tokens)
    due = await asyncio.gather(*(client.post(PORTALE, json={"service_id": service.id}, headers=h) for _ in range(2)))
    assert sorted(r.status_code for r in due) == [201, 409]
    [mia] = (await client.get(PORTALE, headers=h)).json()
    assert mia["service_name"] == "Taglio test" and mia["client_phone"] is None
    assert (await client.delete(f"{PORTALE}/{mia['id']}", headers=h)).status_code == 200
    for sbagliata in ({"collaborator_id": hidden_collaborator.id}, {"service_id": 999},
                      {"preferred_date": str(oggi_salone() - timedelta(days=1))}, {"notes": "x" * 501}):
        r = await client.post(PORTALE, json={"service_id": service.id, **sbagliata}, headers=h)
        assert r.status_code in (400, 404, 422), sbagliata


async def test_due_righe_vecchie_uguali_non_rompono(client, db, client_tokens, client_account, service):
    """Dal gestionale fino al 2026-12-23 se ne potevano fare due."""
    c = (await db.execute(select(Client).where(Client.account_id == client_account.id))).scalar_one()
    db.add_all(WaitlistEntry(client_id=c.id, service_id=service.id) for _ in range(2))
    await db.commit()
    r = await client.post(PORTALE, json={"service_id": service.id}, headers=auth(client_tokens))
    assert r.status_code == 409


async def test_avvisa_manda_davvero(client, db, admin_tokens, other_client, service, email):
    id_ = (await _iscrivi(client, admin_tokens, other_client, service)).json()["id"]
    r = await client.post(f"{ADMIN}/{id_}/notify", json={"testo": "Giovedì alle 15 <b>"}, headers=auth(admin_tokens))
    assert r.status_code == 200 and (r.json()["via"], r.json()["status"]) == (["email"], "notified")
    [(a, oggetto, corpo)] = email
    assert a == other_client.email and "Taglio test" in oggetto and "Giovedì alle 15 &lt;b&gt;" in corpo


async def test_chi_non_ha_recapiti_va_chiamata(client, db, admin_tokens, other_client, service, email):
    other_client.email = None
    await db.commit()
    id_ = (await _iscrivi(client, admin_tokens, other_client, service)).json()["id"]
    url = f"{ADMIN}/{id_}/notify"
    assert (await client.post(url, headers=auth(admin_tokens))).status_code == 409
    [riga] = (await client.get(ADMIN, headers=auth(admin_tokens))).json()
    assert riga["status"] == "waiting"
    r = await client.post(url, json={"solo_segna": True}, headers=auth(admin_tokens))
    assert r.status_code == 200 and (r.json()["via"], email) == ([], [])


async def test_l_appuntamento_chiude_l_iscrizione(client, db, admin_tokens, other_client, collaborator, service, unoffered_service):
    for s in (service, unoffered_service):
        await _iscrivi(client, admin_tokens, other_client, s)
    await client.post("/api/admin/appointments", headers=auth(admin_tokens), json={
        "client_id": other_client.id, "collaborator_id": collaborator.id, "service_ids": [service.id],
        "start_time": "2027-03-02T10:00:00", "end_time": "2027-03-02T11:00:00"})
    stati = dict((await db.execute(select(WaitlistEntry.service_id, WaitlistEntry.status))).all())
    assert stati == {service.id: WaitlistStatus.fulfilled, unoffered_service.id: WaitlistStatus.waiting}
