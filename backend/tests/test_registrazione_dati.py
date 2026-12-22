"""Chi presenta il codice decide password, nome e numero — non l'ultimo che si
è registrato con quell'indirizzo.

Rifare la registrazione su un indirizzo non confermato riscrive la password,
ed è voluto: un account mai confermato non può tenere in ostaggio l'indirizzo.
Ma nei minuti fra la registrazione e il codice poteva farlo un estraneo, e la
cliente confermava col proprio codice un account con la password dell'altro.
"""
from datetime import date

import pytest
from sqlalchemy import select

from app.models.client import Client, ClientAccount
from tests.test_collegamento_per_telefono import (  # noqa: F401 — `codici` è un fixture
    EMAIL, PHONE, REGISTER, VERIFY, VERIFY_PHONE, _registrazione, codici,
)

pytestmark = pytest.mark.asyncio

SUA = "la-password-di-maria-2026"
ALTRUI = "la-password-di-un-altro-2026"
NUMERO_ALTRUI = "+393339998877"


def _dati(**campi):
    return {k: v for k, v in _registrazione(password=SUA, **campi).items() if k != "email"}


async def _accesso(client, password) -> int:
    r = await client.post("/api/public/auth/login", json={"email": EMAIL, "password": password})
    return r.status_code


async def _scheda(db) -> Client:
    return (await db.execute(
        select(Client).join(ClientAccount, Client.account_id == ClientAccount.id)
        .where(ClientAccount.email == EMAIL).execution_options(populate_existing=True)
    )).scalar_one()


async def test_vale_la_password_di_chi_ha_il_codice(client, db, codici):
    await client.post(REGISTER, json=_registrazione(password=SUA))
    await client.post(REGISTER, json=_registrazione(password=ALTRUI, phone=NUMERO_ALTRUI))

    r = await client.post(VERIFY, json={"email": EMAIL, "code": codici["email"][-1], "dati": _dati()})
    assert r.status_code == 200, r.text
    # Il codice WhatsApp va al numero di Maria, non a quello dell'altro.
    assert codici["whatsapp"][-1][0] == PHONE
    r = await client.post(VERIFY_PHONE, json={"email": EMAIL, "code": codici["whatsapp"][-1][1]})
    assert r.status_code == 200, r.text

    assert await _accesso(client, SUA) == 200
    assert await _accesso(client, ALTRUI) == 401


async def test_rifare_la_registrazione_non_sposta_il_numero(client, db, codici):
    """Senza i dati accanto al codice (app vecchia) il numero resta il primo:
    altrimenti chi conosce l'email si farebbe mandare il codice WhatsApp."""
    await client.post(REGISTER, json=_registrazione())
    await client.post(REGISTER, json=_registrazione(phone=NUMERO_ALTRUI))
    await client.post(VERIFY, json={"email": EMAIL, "code": codici["email"][-1]})
    assert codici["whatsapp"][-1][0] == PHONE


async def test_chi_corregge_un_errore_rifacendola_tiene_i_dati_giusti(client, db, codici):
    await client.post(REGISTER, json=_registrazione(first_name="Mraia", phone=NUMERO_ALTRUI))
    await client.post(REGISTER, json=_registrazione(birth_date="1991-05-13"))
    await client.post(VERIFY, json={
        "email": EMAIL, "code": codici["email"][-1], "dati": _dati(birth_date="1991-05-13"),
    })
    scheda = await _scheda(db)
    assert (scheda.first_name, scheda.phone, scheda.birth_date) == ("Maria", PHONE, date(1991, 5, 13))


async def test_col_codice_sbagliato_i_dati_non_contano(client, db, codici):
    await client.post(REGISTER, json=_registrazione(password=SUA))
    giusto = codici["email"][-1]
    sbagliato = "000000" if giusto != "000000" else "111111"
    r = await client.post(VERIFY, json={
        "email": EMAIL, "code": sbagliato,
        "dati": {"password": ALTRUI, "phone": NUMERO_ALTRUI, "first_name": "Altro"},
    })
    assert r.status_code == 400
    scheda = await _scheda(db)
    assert (scheda.first_name, scheda.phone) == ("Maria", PHONE)
    await client.post(VERIFY, json={"email": EMAIL, "code": giusto})
    await client.post(VERIFY_PHONE, json={"email": EMAIL, "code": codici["whatsapp"][-1][1]})
    assert await _accesso(client, SUA) == 200


async def test_dal_login_arriva_solo_la_password(client, db, codici):
    await client.post(REGISTER, json=_registrazione(password=SUA))
    r = await client.post(VERIFY, json={
        "email": EMAIL, "code": codici["email"][-1], "dati": {"password": SUA},
    })
    assert r.status_code == 200, r.text
    assert (await _scheda(db)).first_name == "Maria"


class TestSchedeDisattivate:
    """Una scheda eliminata o già unita non la vede più nessuno: l'account che
    ci finiva dentro entrava ma non poteva prenotare."""

    async def _completa(self, client, codici):
        await client.post(REGISTER, json=_registrazione())
        await client.post(VERIFY, json={"email": EMAIL, "code": codici["email"][-1]})
        r = await client.post(VERIFY_PHONE, json={"email": EMAIL, "code": codici["whatsapp"][-1][1]})
        assert r.status_code == 200, r.text

    async def test_una_scheda_eliminata_non_si_riprende(self, client, db, codici):
        vecchia = Client(first_name="Maria", last_name="Rossi", email=EMAIL, is_active=False)
        db.add(vecchia)
        await db.commit()
        await self._completa(client, codici)
        scheda = await _scheda(db)
        assert scheda.is_active and scheda.id != vecchia.id

    async def test_quella_buona_non_finisce_dentro_quella_spenta(self, client, db, codici):
        spenta = Client(first_name="Maria", last_name="Rossi", email=EMAIL, is_active=False)
        db.add(spenta)
        await db.flush()
        buona = Client(first_name="Maria", last_name="Rossi", phone=PHONE, is_active=True)
        db.add(buona)
        await db.commit()
        await self._completa(client, codici)
        scheda = await _scheda(db)
        assert scheda.id == buona.id and scheda.is_active

    async def test_nemmeno_se_la_propria_e_stata_eliminata_a_meta(self, client, db, codici):
        await client.post(REGISTER, json=_registrazione())
        await client.post(VERIFY, json={"email": EMAIL, "code": codici["email"][-1]})
        propria = await _scheda(db)
        propria.is_active = False
        buona = Client(first_name="Maria", last_name="Rossi", phone=PHONE, is_active=True)
        db.add(buona)
        await db.commit()
        r = await client.post(VERIFY_PHONE, json={"email": EMAIL, "code": codici["whatsapp"][-1][1]})
        assert r.status_code == 200, r.text
        scheda = await _scheda(db)
        assert scheda.id == buona.id and scheda.is_active
