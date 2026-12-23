"""Le protezioni minori della revisione del 2026-12-22: cosa risponde il server
ai dati impossibili, a chi prova indirizzi, e a due richieste insieme."""
import asyncio

import pytest
from sqlalchemy import select

import bootstrap
from app.models.client import Client
from app.models.user import User, UserRole
from app.utils.auth import hash_password
from tests.conftest import ADMIN_PASSWORD, auth

pytestmark = pytest.mark.asyncio


async def test_un_testo_troppo_lungo_non_e_un_guasto(client, admin_tokens, other_client):
    """Il campo del cognome tiene 100 caratteri: 500, e il salone leggeva
    «errore del server» senza sapere cosa correggere."""
    r = await client.put(
        f"/api/admin/clients/{other_client.id}", json={"last_name": "a" * 5000},
        headers=auth(admin_tokens),
    )
    assert r.status_code == 422, r.text


async def test_i_caratteri_nulli_non_sono_un_guasto(client, admin_tokens):
    r = await client.get(
        "/api/admin/clients", params={"search": "a\x00b"}, headers=auth(admin_tokens),
    )
    assert r.status_code in (200, 422), r.text
    r = await client.post(
        "/api/public/auth/login", json={"email": "x@nsh-test.it", "password": "a\x00b"}
    )
    assert r.status_code == 401, r.text


async def test_il_nome_non_puo_contenere_un_indirizzo(client):
    """Il nome finisce nelle email del salone: un sito lì dentro è una
    pubblicità spedita col nostro mittente."""
    r = await client.post("/api/public/auth/register", json={
        "first_name": "Vinci su http://truffa.example", "last_name": "Rossi",
        "email": "nuova@nsh-test.it", "phone": "+393331112233", "password": "password-lunga-1",
    })
    assert r.status_code == 422, r.text


async def test_la_scheda_dice_con_quale_email_entra(client, db, admin_tokens, client_account):
    scheda = (await db.execute(select(Client).where(Client.account_id == client_account.id))).scalar_one()
    url = f"/api/admin/clients/{scheda.id}"
    h = auth(admin_tokens)
    assert (await client.get(url, headers=h)).json()["portal_email"] is None
    r = await client.put(url, json={"email": "nuova@nsh-test.it"}, headers=h)
    assert r.json()["email"] == "nuova@nsh-test.it"
    assert r.json()["portal_email"] == client_account.email


async def test_due_admin_che_si_disattivano_a_vicenda(client, db, admin_user, admin_tokens):
    """Uno dei due deve restare."""
    altro = User(
        email="seconda@nsh-test.it", role=UserRole.admin,
        password_hash=await hash_password(ADMIN_PASSWORD),
    )
    db.add(altro)
    await db.commit()
    token = (await client.post(
        "/api/admin/auth/login", json={"email": altro.email, "password": ADMIN_PASSWORD}
    )).json()
    await asyncio.gather(
        client.put(f"/api/admin/team/{altro.id}", json={"role": "collaborator"}, headers=auth(admin_tokens)),
        client.put(f"/api/admin/team/{admin_user.id}", json={"role": "collaborator"}, headers=auth(token)),
    )
    attivi = (await db.execute(
        select(User.id).where(User.role == UserRole.admin, User.is_active == True)  # noqa: E712
    )).scalars().all()
    assert len(attivi) >= 1


async def test_lo_staff_non_prende_l_email_di_una_cliente(
    client, admin_tokens, collaborator_user, client_account,
):
    r = await client.put(
        f"/api/admin/team/{collaborator_user.id}", json={"email": client_account.email},
        headers=auth(admin_tokens),
    )
    assert r.status_code == 400 and "cliente" in r.json()["detail"]


async def test_un_admin_con_un_altra_email_non_ferma_l_avvio(db, admin_user):
    """`ADMIN_EMAIL` resta quella di prima dopo che l'admin l'ha cambiata."""
    await bootstrap.ensure_admin(db, "vecchia@nsh-test.it", None)
    assert (await db.execute(select(User.email))).scalars().all() == [admin_user.email]


async def test_il_guasto_ha_il_suo_numero_di_richiesta(client, monkeypatch, admin_tokens):
    """Il 500 lo scriveva Starlette, fuori dal registro: senza `X-Request-ID` e
    senza intestazioni CORS, che nel browser diventa «problema di rete»."""
    import app.api.admin.team as team

    async def rotto(*a, **k):
        raise RuntimeError("prova")
    monkeypatch.setattr(team, "_decorate", rotto)
    r = await client.get("/api/admin/team", headers={
        **auth(admin_tokens), "Origin": "http://localhost:5173",
    })
    assert r.status_code == 500
    assert r.headers.get("X-Request-ID")
    assert r.headers.get("access-control-allow-origin")
