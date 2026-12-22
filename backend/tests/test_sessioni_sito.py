"""Cambiare la password chiude anche le sessioni del sito.

Prima chiudeva solo i telefoni: un refresh token copiato da un browser
continuava a rinnovarsi, sette giorni alla volta, qualunque password si
mettesse.
"""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.models.client import Client
from app.utils.auth import create_access_token, create_refresh_token
from tests.conftest import (
    ADMIN_PASSWORD, CLIENT_PASSWORD, COLLAB_PASSWORD, auth,
)

pytestmark = pytest.mark.asyncio

NUOVA = "una-password-nuova"
STAFF = ("/api/admin/auth/me", "/api/admin/auth/refresh")
PORTALE = ("/api/public/appointments", "/api/public/auth/refresh")


async def _dentro(client, tokens, dove) -> tuple[int, int]:
    pagina, rinnovo = dove
    return (
        (await client.get(pagina, headers=auth(tokens))).status_code,
        (await client.post(rinnovo, json={"refresh_token": tokens["refresh_token"]})).status_code,
    )


class TestStaff:
    async def test_cambio_dal_sito_fuori_gli_altri_browser(
        self, client, admin_user, admin_tokens
    ):
        questo = (await client.post("/api/admin/auth/login", json={
            "email": admin_user.email, "password": ADMIN_PASSWORD})).json()
        r = await client.post("/api/admin/team/me/password", headers=auth(questo), json={
            "current_password": ADMIN_PASSWORD, "new_password": NUOVA})
        assert r.status_code == 200
        assert await _dentro(client, admin_tokens, STAFF) == (401, 401)
        assert await _dentro(client, questo, STAFF) == (401, 401)
        # Chi l'ha cambiata prosegue coi token ricevuti.
        assert await _dentro(client, r.json(), STAFF) == (200, 200)

    async def test_reset_dall_admin(
        self, client, collaborator_user, collab_tokens, admin_tokens
    ):
        r = await client.post(
            f"/api/admin/team/{collaborator_user.id}/reset-password",
            headers=auth(admin_tokens), json={"new_password": NUOVA})
        assert r.status_code == 204
        assert await _dentro(client, collab_tokens, STAFF) == (401, 401)
        assert await _dentro(client, admin_tokens, STAFF) == (200, 200), "l'admin non c'entra"

    async def test_riattivare_non_riapre_le_sessioni_di_prima(
        self, client, collaborator_user, collab_tokens, admin_tokens
    ):
        for attivo in (False, True):
            await client.put(f"/api/admin/team/{collaborator_user.id}",
                             headers=auth(admin_tokens), json={"is_active": attivo})
        assert await _dentro(client, collab_tokens, STAFF) == (401, 401)

    async def test_token_di_prima_del_rilascio(self, client, admin_user):
        """Senza `v`: valgono finché la password non cambia, poi basta."""
        vecchi = {
            "access_token": create_access_token(admin_user.id, {"role": "admin"}),
            "refresh_token": create_refresh_token(admin_user.id, {"role": "admin"}),
        }
        assert await _dentro(client, vecchi, STAFF) == (200, 200)
        await client.post("/api/admin/team/me/password", headers=auth(vecchi), json={
            "current_password": ADMIN_PASSWORD, "new_password": NUOVA})
        assert await _dentro(client, vecchi, STAFF) == (401, 401)


class TestCliente:
    async def test_link_della_mail(self, client, db, client_account, client_tokens):
        client_account.reset_token = "prova"
        client_account.reset_token_expires = datetime.now(timezone.utc) + timedelta(hours=1)
        await db.commit()
        r = await client.post("/api/public/auth/reset-password",
                              json={"token": "prova", "new_password": NUOVA})
        assert r.status_code == 200
        assert await _dentro(client, client_tokens, PORTALE) == (401, 401)

    async def test_reset_dal_salone(
        self, client, db, client_account, client_tokens, admin_tokens
    ):
        scheda = (await db.execute(
            select(Client.id).where(Client.account_id == client_account.id))).scalar_one()
        r = await client.post(f"/api/admin/clients/{scheda}/reset-password",
                              headers=auth(admin_tokens), json={"new_password": NUOVA})
        assert r.status_code == 204
        assert await _dentro(client, client_tokens, PORTALE) == (401, 401)

    async def test_cambia_la_sua(self, client, client_account, client_tokens):
        url = "/api/public/auth/change-password"
        r = await client.post(url, headers=auth(client_tokens), json={
            "current_password": "non-quella", "new_password": NUOVA})
        assert r.status_code == 400
        assert await _dentro(client, client_tokens, PORTALE) == (200, 200)

        r = await client.post(url, headers=auth(client_tokens), json={
            "current_password": CLIENT_PASSWORD, "new_password": NUOVA})
        assert r.status_code == 200, r.text
        assert await _dentro(client, client_tokens, PORTALE) == (401, 401)
        assert await _dentro(client, r.json(), PORTALE) == (200, 200)
        # I token nuovi restano da cliente.
        assert (await client.get(STAFF[0], headers=auth(r.json()))).status_code == 401
        for password, stato in ((CLIENT_PASSWORD, 401), (NUOVA, 200)):
            r = await client.post("/api/auth/login", json={
                "email": client_account.email, "password": password})
            assert r.status_code == stato

    async def test_un_token_dello_staff_non_cambia_la_password_di_una_cliente(
        self, client, client_account, collab_tokens
    ):
        r = await client.post("/api/public/auth/change-password", headers=auth(collab_tokens),
                              json={"current_password": COLLAB_PASSWORD, "new_password": NUOVA})
        assert r.status_code == 401
