"""Una scheda eliminata si ripristina, e nel frattempo la cliente sa perché.

Prima «Elimina» non si annullava senza toccare il database: la cliente entrava,
ogni prenotazione rispondeva «Profilo cliente non trovato» e registrarsi di
nuovo non si poteva.
"""
import pytest
from sqlalchemy import select

from app.models.client import Client
from tests.conftest import CLIENT_PASSWORD, auth

pytestmark = pytest.mark.asyncio

ELENCO = "/api/admin/clients"


@pytest.fixture
def entra(client, client_account):
    async def _entra(porta="/api/auth/login"):
        return await client.post(porta, json={
            "email": client_account.email, "password": CLIENT_PASSWORD, "piattaforma": "web"})
    return _entra


@pytest.fixture
def scheda(db, client_account):
    async def _scheda():
        return (await db.execute(
            select(Client.id).where(Client.account_id == client_account.id))).scalar_one()
    return _scheda


async def _ids(client, tokens, url, **params):
    r = await client.get(url, headers=auth(tokens), params=params)
    assert r.status_code == 200, r.text
    return [c["id"] for c in r.json()["items"]]


async def test_eliminata_e_ripristinata(client, admin_tokens, client_tokens, scheda, entra):
    id_ = await scheda()
    telefono = (await entra("/api/app/auth/login")).json()
    assert (await client.delete(f"{ELENCO}/{id_}", headers=auth(admin_tokens))).status_code == 204

    assert await _ids(client, admin_tokens, ELENCO) == []
    assert await _ids(client, admin_tokens, f"{ELENCO}/deleted") == [id_]
    assert await _ids(client, admin_tokens, f"{ELENCO}/deleted", search="giulia") == [id_]
    assert await _ids(client, admin_tokens, f"{ELENCO}/deleted", search="nessuna") == []

    for porta in ("/api/auth/login", "/api/public/auth/login", "/api/app/auth/login"):
        r = await entra(porta)
        assert r.status_code == 403 and "Contatta il salone" in r.json()["detail"], porta
    rinnovi = [("/api/public/auth/refresh", client_tokens), ("/api/app/auth/refresh", telefono)]
    for url, t in rinnovi:
        r = await client.post(url, json={"refresh_token": t["refresh_token"]})
        assert r.status_code == 401, url

    r = await client.post(f"{ELENCO}/{id_}/restore", headers=auth(admin_tokens))
    assert r.status_code == 200 and r.json()["is_active"] is True
    assert await _ids(client, admin_tokens, ELENCO) == [id_]
    assert await _ids(client, admin_tokens, f"{ELENCO}/deleted") == []
    assert (await entra()).status_code == 200


async def test_password_sbagliata_non_dice_che_la_scheda_e_eliminata(
    client, admin_tokens, client_account, scheda
):
    await client.delete(f"{ELENCO}/{await scheda()}", headers=auth(admin_tokens))
    r = await client.post("/api/auth/login", json={
        "email": client_account.email, "password": "sbagliata"})
    assert r.status_code == 401


async def test_ripristinare_non_riaccende_un_account_spento(
    client, db, admin_tokens, client_account, scheda, entra
):
    id_ = await scheda()
    client_account.is_active = False
    await db.commit()
    await client.delete(f"{ELENCO}/{id_}", headers=auth(admin_tokens))
    await client.post(f"{ELENCO}/{id_}/restore", headers=auth(admin_tokens))
    assert (await entra()).status_code == 403


async def test_le_schede_unite_non_si_ripristinano(client, db, admin_tokens):
    a, b = (Client(first_name="Anna", last_name="Neri", notes=n) for n in ("nota", None))
    db.add_all([a, b])
    await db.commit()
    r = await client.post(f"{ELENCO}/{b.id}/merge", headers=auth(admin_tokens),
                          json={"source_id": a.id})
    assert r.status_code == 200
    assert await _ids(client, admin_tokens, f"{ELENCO}/deleted") == []
    r = await client.post(f"{ELENCO}/{a.id}/restore", headers=auth(admin_tokens))
    assert r.status_code == 400


async def test_solo_admin(client, collab_tokens):
    assert (await client.get(f"{ELENCO}/deleted", headers=auth(collab_tokens))).status_code == 403
    assert (await client.post(f"{ELENCO}/1/restore", headers=auth(collab_tokens))).status_code == 403
