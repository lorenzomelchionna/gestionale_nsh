"""`Maria@…` e `maria@…` sono la stessa casella, quindi lo stesso account."""
import pytest
from sqlalchemy import func, select

from app.models.client import Client, ClientAccount
from tests.conftest import ADMIN_PASSWORD, CLIENT_PASSWORD, auth

pytestmark = pytest.mark.asyncio


def _registrazione(email: str) -> dict:
    return {
        "first_name": "Maria", "last_name": "Prova", "phone": "+393331234567",
        "email": email, "password": "password-lunga", "birth_date": "1990-01-01",
    }


@pytest.mark.parametrize("porta", ["/api/auth/login", "/api/public/auth/login"])
async def test_la_cliente_entra_con_la_maiuscola(client, client_account, porta):
    r = await client.post(porta, json={"email": "Cliente@NSH-test.it", "password": CLIENT_PASSWORD})
    assert r.status_code == 200, r.text


async def test_lo_staff_entra_con_la_maiuscola(client, admin_user):
    r = await client.post("/api/admin/auth/login", json={
        "email": admin_user.email.upper(), "password": ADMIN_PASSWORD})
    assert r.status_code == 200


async def test_niente_secondo_account(client, db, client_account):
    r = await client.post("/api/public/auth/register", json=_registrazione("Cliente@nsh-test.it"))
    assert r.status_code == 400
    assert (await db.execute(select(func.count()).select_from(ClientAccount))).scalar_one() == 1


async def test_l_indirizzo_dello_staff_resta_riservato(client, admin_user):
    r = await client.post("/api/public/auth/register", json=_registrazione(admin_user.email.title()))
    assert r.status_code == 400
    assert "già registrata" in r.json()["detail"]


async def test_in_tabella_minuscola_anche_senza_passare_dagli_schemi(client, db, admin_tokens):
    r = await client.post("/api/admin/clients", headers=auth(admin_tokens), json={
        "first_name": "Rosa", "last_name": "Verdi", "email": "Rosa.Verdi@Example.it"})
    assert r.json()["email"] == "rosa.verdi@example.it"
    scheda = Client(first_name="A", last_name="B", email=" Mista@Example.it ")
    assert scheda.email == "mista@example.it"
