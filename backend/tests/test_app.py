"""L'app: accesso, sessioni, chiusura da lontano, versione minima.

La parte che conta è che una sessione chiusa resti fuori **subito**, e che i
token dell'app non aprano niente che quelli del sito non aprirebbero.
"""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.config import Settings, settings
from app.models.sessione_app import SessioneApp
from app.models.user import User
from app.services import sessioni_app
from app.services.funzioni import FUNZIONI
from tests.conftest import ADMIN_PASSWORD, CLIENT_PASSWORD, COLLAB_PASSWORD, auth
from tests.test_permissions_matrix import actual_guards

LOGIN, REFRESH = "/api/app/auth/login", "/api/app/auth/refresh"
AGENDA = "/api/admin/appointments"


async def entra(http, email, password, piattaforma="android", **altro) -> dict:
    r = await http.post(LOGIN, json={
        "email": email, "password": password, "piattaforma": piattaforma, **altro,
    })
    assert r.status_code == 200, r.text
    return r.json()


async def rinnova(http, tokens):
    return await http.post(REFRESH, json={"refresh_token": tokens["refresh_token"]})


async def riga(session_factory, **filtri) -> SessioneApp:
    async with session_factory() as s:
        return (await s.execute(
            select(SessioneApp).filter_by(**filtri).order_by(SessioneApp.id.desc()).limit(1)
        )).scalar_one()


@pytest.fixture
async def admin_app(client, admin_user):
    return await entra(client, admin_user.email, ADMIN_PASSWORD, dispositivo="Pixel")


@pytest.fixture
async def cliente_app(client, client_account):
    return await entra(client, client_account.email, CLIENT_PASSWORD)


class TestAccesso:
    async def test_staff_entra_e_usa_le_rotte_del_gestionale(self, client, admin_app):
        assert admin_app["persona"]["audience"] == "staff"
        assert admin_app["persona"]["role"] == "admin"
        assert (await client.get(AGENDA, headers=auth(admin_app))).status_code == 200

    async def test_cliente_entra_ma_non_nello_staff(self, client, cliente_app):
        assert cliente_app["persona"]["audience"] == "client"
        assert cliente_app["persona"]["nome"] == "Giulia Test"
        assert (await client.get("/api/public/appointments", headers=auth(cliente_app))).status_code == 200
        assert (await client.get(AGENDA, headers=auth(cliente_app))).status_code == 401

    async def test_cliente_con_lo_stesso_id_di_un_admin(self, client, admin_user, cliente_app):
        """La forma esatta della escalation di allora: id uguali, tabelle diverse."""
        assert admin_user.id == 1
        assert (await client.get("/api/app/me", headers=auth(cliente_app))).json()["audience"] == "client"
        assert (await client.get("/api/admin/team", headers=auth(cliente_app))).status_code == 401

    async def test_password_sbagliata(self, client, admin_user):
        r = await client.post(LOGIN, json={
            "email": admin_user.email, "password": "no", "piattaforma": "web"})
        assert r.status_code == 401

    @pytest.mark.parametrize("campo", ["email_verified", "phone_verified", "is_active"])
    async def test_stessi_rifiuti_del_sito(self, client, db, client_account, campo):
        setattr(client_account, campo, False)
        await db.commit()
        corpo = {"email": client_account.email, "password": CLIENT_PASSWORD}
        app_ = await client.post(LOGIN, json={**corpo, "piattaforma": "android"})
        sito = await client.post("/api/auth/login", json=corpo)
        assert app_.status_code == sito.status_code == 403
        assert app_.json() == sito.json()

    async def test_il_refresh_non_e_in_tabella(self, client, session_factory, admin_app):
        s = await riga(session_factory)
        assert admin_app["refresh_token"].split(".")[1] not in str(vars(s))

    @pytest.mark.parametrize(("piattaforma", "giorni"), [("android", 90), ("web", 30)])
    async def test_durata(self, client, session_factory, admin_user, piattaforma, giorni):
        await entra(client, admin_user.email, ADMIN_PASSWORD, piattaforma)
        resta = (await riga(session_factory)).scade_il - datetime.now(timezone.utc)
        assert timedelta(days=giorni, minutes=-5) < resta <= timedelta(days=giorni)

    async def test_oltre_venti_si_chiude_la_meno_usata(self, client, admin_user, monkeypatch):
        monkeypatch.setattr(sessioni_app, "MASSIMO_PER_ACCOUNT", 2)
        prima, seconda, terza = [
            await entra(client, admin_user.email, ADMIN_PASSWORD) for _ in range(3)
        ]
        stati = [(await client.get("/api/app/me", headers=auth(t))).status_code
                 for t in (prima, seconda, terza)]
        assert stati == [401, 200, 200]


class TestRinnovo:
    async def test_rinnova_e_allunga(self, client, session_factory, db, admin_app):
        s = (await db.execute(select(SessioneApp))).scalar_one()
        s.scade_il = datetime.now(timezone.utc) + timedelta(days=1)
        await db.commit()
        r = await client.post(REFRESH, json={
            "refresh_token": admin_app["refresh_token"], "versione": "1.3.0"})
        assert r.status_code == 200
        assert r.json()["refresh_token"] != admin_app["refresh_token"]
        dopo = await riga(session_factory)
        assert dopo.scade_il > datetime.now(timezone.utc) + timedelta(days=89)
        assert dopo.versione_app == "1.3.0"

    async def test_risposta_persa_per_strada(self, client, admin_app):
        """La rete cade prima della risposta: l'app riprova col token vecchio."""
        assert (await rinnova(client, admin_app)).status_code == 200
        di_nuovo = await rinnova(client, admin_app)
        assert di_nuovo.status_code == 200
        assert (await client.get("/api/app/me", headers=auth(di_nuovo.json()))).status_code == 200
        assert (await rinnova(client, di_nuovo.json())).status_code == 200

    async def test_token_vecchio_dopo_l_uso_del_nuovo_chiude_tutto(
        self, client, session_factory, admin_app
    ):
        nuovi = (await rinnova(client, admin_app)).json()
        assert (await client.get("/api/app/me", headers=auth(nuovi))).status_code == 200
        assert (await rinnova(client, admin_app)).status_code == 401
        assert (await client.get("/api/app/me", headers=auth(nuovi))).status_code == 401
        assert (await riga(session_factory)).motivo_chiusura == "refresh_riusato"

    async def test_un_segreto_a_caso_non_chiude_la_sessione(self, client, admin_app):
        id_ = admin_app["refresh_token"].split(".")[0]
        for finto in (f"{id_}.inventato", "999.x", "²." + "x", "abc", ".", f"{id_}.", "9" * 30 + ".x"):
            assert (await client.post(REFRESH, json={"refresh_token": finto})).status_code == 401
        assert (await client.get("/api/app/me", headers=auth(admin_app))).status_code == 200

    async def test_scaduta(self, client, db, admin_app):
        s = (await db.execute(select(SessioneApp))).scalar_one()
        s.scade_il = datetime.now(timezone.utc) - timedelta(seconds=1)
        await db.commit()
        assert (await rinnova(client, admin_app)).status_code == 401
        assert (await client.get(AGENDA, headers=auth(admin_app))).status_code == 401

    async def test_non_si_scambia_col_sito(self, client, admin_app, admin_tokens):
        for rotta in ("/api/admin/auth/refresh", "/api/public/auth/refresh"):
            r = await client.post(rotta, json={"refresh_token": admin_app["refresh_token"]})
            assert r.status_code == 401
            r = await client.post(rotta, json={"refresh_token": admin_app["access_token"]})
            assert r.status_code == 401
        assert (await rinnova(client, admin_tokens)).status_code in (401, 422)


class TestChiusura:
    async def test_da_lontano_vale_subito(self, client, admin_user, admin_app):
        altro = await entra(client, admin_user.email, ADMIN_PASSWORD)
        elenco = (await client.get("/api/app/sessions", headers=auth(altro))).json()
        assert [s["questa"] for s in elenco] == [True, False]
        assert elenco[1]["dispositivo"] == "Pixel"
        r = await client.delete(f"/api/app/sessions/{elenco[1]['id']}", headers=auth(altro))
        assert r.status_code == 204
        assert (await client.get(AGENDA, headers=auth(admin_app))).status_code == 401
        assert (await rinnova(client, admin_app)).status_code == 401
        assert (await client.get(AGENDA, headers=auth(altro))).status_code == 200

    async def test_uscire(self, client, admin_app):
        assert (await client.post("/api/app/auth/logout", headers=auth(admin_app))).status_code == 204
        assert (await client.get("/api/app/me", headers=auth(admin_app))).status_code == 401

    async def test_non_si_chiude_quella_di_un_altra(
        self, client, session_factory, admin_user, admin_app, cliente_app
    ):
        id_admin = (await riga(session_factory, user_id=admin_user.id)).id
        r = await client.delete(f"/api/app/sessions/{id_admin}", headers=auth(cliente_app))
        assert r.status_code == 404
        assert (await client.get("/api/app/me", headers=auth(admin_app))).status_code == 200

    async def test_l_admin_scollega_un_collaboratore(
        self, client, collaborator_user, admin_tokens, collab_tokens
    ):
        telefono = await entra(client, collaborator_user.email, COLLAB_PASSWORD)
        base = f"/api/admin/team/{collaborator_user.id}/app-sessions"
        assert (await client.get(base, headers=auth(collab_tokens))).status_code == 403
        [s] = (await client.get(base, headers=auth(admin_tokens))).json()
        assert set(s) == {"id", "piattaforma", "dispositivo", "versione_app",
                          "creata_il", "ultimo_uso", "scade_il"}
        assert (await client.delete(f"{base}/{s['id']}", headers=auth(admin_tokens))).status_code == 204
        assert (await client.get(AGENDA, headers=auth(telefono))).status_code == 401
        # Il sito dello stesso collaboratore non c'entra.
        assert (await client.get(AGENDA, headers=auth(collab_tokens))).status_code == 200

    async def test_cambio_password_tiene_solo_il_telefono_da_cui_si_cambia(
        self, client, admin_user, admin_app
    ):
        altro = await entra(client, admin_user.email, ADMIN_PASSWORD)
        r = await client.post("/api/admin/team/me/password", headers=auth(altro), json={
            "current_password": ADMIN_PASSWORD, "new_password": "una-password-nuova"})
        assert r.status_code == 204
        assert (await client.get("/api/app/me", headers=auth(admin_app))).status_code == 401
        assert (await client.get("/api/app/me", headers=auth(altro))).status_code == 200

    async def test_reset_dall_admin_e_disattivazione(
        self, client, collaborator_user, admin_tokens
    ):
        base = f"/api/admin/team/{collaborator_user.id}"
        telefono = await entra(client, collaborator_user.email, COLLAB_PASSWORD)
        r = await client.post(f"{base}/reset-password", headers=auth(admin_tokens),
                              json={"new_password": "altra-password-lunga"})
        assert r.status_code == 204
        assert (await client.get("/api/app/me", headers=auth(telefono))).status_code == 401

        telefono = await entra(client, collaborator_user.email, "altra-password-lunga")
        for attivo in (False, True):
            r = await client.put(base, headers=auth(admin_tokens), json={"is_active": attivo})
            assert r.status_code == 200
            # Riattivarlo non riaccende il telefono di prima.
            assert (await client.get("/api/app/me", headers=auth(telefono))).status_code == 401
            assert (await rinnova(client, telefono)).status_code == 401

    async def test_reset_della_cliente(self, client, db, client_account, cliente_app):
        client_account.reset_token = "prova-reset"
        client_account.reset_token_expires = datetime.now(timezone.utc) + timedelta(hours=1)
        await db.commit()
        r = await client.post("/api/public/auth/reset-password", json={
            "token": "prova-reset", "new_password": "password-nuova-cliente"})
        assert r.status_code == 200
        assert (await client.get("/api/app/me", headers=auth(cliente_app))).status_code == 401

    async def test_pulizia(self, db, session_factory, client, admin_user):
        for _ in range(3):
            await entra(client, admin_user.email, ADMIN_PASSWORD)
        a, b, c = (await db.execute(select(SessioneApp).order_by(SessioneApp.id))).scalars().all()
        adesso = datetime.now(timezone.utc)
        a.chiusa_il = adesso - timedelta(days=31)
        b.chiusa_il = adesso - timedelta(days=2)
        await db.commit()
        assert await sessioni_app.pulisci(db) == 1
        await db.commit()
        rimaste = (await db.execute(select(SessioneApp.id).order_by(SessioneApp.id))).scalars().all()
        assert rimaste == [b.id, c.id]


class TestConfineColSito:
    async def test_token_del_sito_sulle_rotte_dell_app(self, client, admin_tokens, client_tokens):
        for t in (admin_tokens, client_tokens):
            assert (await client.get("/api/app/me", headers=auth(t))).status_code == 401

    async def test_il_sito_non_crea_sessioni(self, db, admin_tokens, client_tokens):
        assert (await db.execute(select(SessioneApp))).first() is None


class TestStato:
    async def test_senza_configurazione(self, client):
        assert (await client.get("/api/app/status?versione=0.1")).json() == {
            "versione_minima": None, "aggiornamento_obbligatorio": False,
            "manutenzione": False, "messaggio": None, "push_web_chiave": None,
        }

    @pytest.mark.parametrize(("versione", "vecchia"), [
        ("1.9.9", True), ("1.10", False), ("1.10.0", False), ("2", False), ("1.2.99", True),
    ])
    async def test_versione_minima(self, client, monkeypatch, versione, vecchia):
        monkeypatch.setattr(settings, "APP_VERSIONE_MINIMA", "1.10.0")
        r = (await client.get(f"/api/app/status?versione={versione}")).json()
        assert r["aggiornamento_obbligatorio"] is vecchia

    async def test_manutenzione(self, client, monkeypatch):
        monkeypatch.setattr(settings, "APP_MANUTENZIONE", "Torniamo fra poco")
        r = (await client.get("/api/app/status")).json()
        assert r["manutenzione"] and r["messaggio"] == "Torniamo fra poco"

    async def test_versione_illeggibile(self, client):
        assert (await client.get("/api/app/status?versione=ultima")).status_code == 422

    def test_refuso_nella_configurazione(self):
        with pytest.raises(ValueError, match="APP_VERSIONE_MINIMA"):
            Settings(APP_VERSIONE_MINIMA="v1.2", APP_ENV="development")


class TestFunzioni:
    @pytest.mark.parametrize("nome", sorted(FUNZIONI))
    def test_il_livello_e_quello_della_rotta(self, nome):
        livello, metodo, rotta = FUNZIONI[nome]
        assert actual_guards()[(metodo, rotta)] == livello

    async def test_collaboratore_senza_le_funzioni_da_admin(self, client, collaborator_user):
        f = (await entra(client, collaborator_user.email, COLLAB_PASSWORD))["persona"]["funzioni"]
        assert "chat.rispondere" in f and "incassi.registrare" not in f

    async def test_cliente_solo_le_sue(self, cliente_app):
        assert cliente_app["persona"]["funzioni"] == ["prenotazioni.proprie"]


async def test_limite_sull_accesso(client, admin_user):
    from app.rate_limit import limiter
    limiter.enabled = True
    limiter.reset()
    try:
        stati = [(await client.post(LOGIN, json={
            "email": admin_user.email, "password": "no", "piattaforma": "web",
        })).status_code for _ in range(11)]
    finally:
        limiter.reset()
    assert stati[-1] == 429 and stati[0] == 401


async def test_cancellare_la_persona_cancella_le_sessioni(client, db, collaborator_user):
    await entra(client, collaborator_user.email, COLLAB_PASSWORD)
    await db.delete(await db.get(User, collaborator_user.id))
    await db.commit()
    assert (await db.execute(select(SessioneApp))).first() is None
