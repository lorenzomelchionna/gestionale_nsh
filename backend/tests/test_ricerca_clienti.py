"""La ricerca delle clienti (`services/ricerca_clienti.py`): accenti, nome e
cognome insieme, e i nomi scritti male quando non c'è altro."""
import pytest

from app.models.client import Client
from tests.conftest import auth

URL = "/api/admin/clients"


@pytest.fixture
async def rubrica(db):
    for nome, cognome, telefono, email in [
        ("Nicolò", "Bassi", "+393330000011", None),
        ("Sara", "Esposito", "+393330000012", "sara@esempio.it"),
        ("Mario", "Verdi", "+393330000013", None),
        ("Maria", "Neri", "+393330000014", None),
        ("Giulia", "Marino", "+393330000015", None),
        ("Anna", "Spazi", "+39 333 1234567", None),
    ]:
        db.add(Client(first_name=nome, last_name=cognome, phone=telefono, email=email))
    await db.commit()


@pytest.fixture
def cerca(client, admin_tokens, rubrica):
    async def _cerca(testo, **altro):
        r = await client.get(URL, headers=auth(admin_tokens), params={"search": testo, **altro})
        assert r.status_code == 200, r.text
        dati = r.json()
        nomi = [f"{c['first_name']} {c['last_name']}" for c in dati["items"]]
        return nomi, dati["total"]
    return _cerca


@pytest.mark.parametrize("testo, atteso", [
    ("Nicolo", "Nicolò Bassi"),
    ("nicolò", "Nicolò Bassi"),
    ("Esposto", "Sara Esposito"),
    ("Marinno", "Giulia Marino"),
    ("giula marino", "Giulia Marino"),
    ("sara esposito", "Sara Esposito"),
    ("Esposito Sara", "Sara Esposito"),
    ("0000012", "Sara Esposito"),
    ("sara@esempio", "Sara Esposito"),
    # Il telefono come lo si scrive, e una scheda salvata con gli spazi dentro
    ("333 000 0012", "Sara Esposito"),
    ("+39 333-0000012", "Sara Esposito"),
    ("3331234567", "Anna Spazi"),
    ("333 1234", "Anna Spazi"),
    ("  Verdi ", "Mario Verdi"),
])
async def test_trova(cerca, testo, atteso):
    nomi, _ = await cerca(testo)
    assert nomi and nomi[0] == atteso


async def test_chi_scrive_giusto_non_vede_i_nomi_simili(cerca):
    """«Mario» c'è: Maria e Marino non devono comparire."""
    assert await cerca("Mario") == (["Mario Verdi"], 1)


@pytest.mark.parametrize("testo", ["zzzzqq", "0000019", "333 999 9", "sara@esempoi", "xy", "Nicolò 9"])
async def test_non_inventa(cerca, testo):
    assert await cerca(testo) == ([], 0)


async def test_senza_testo_tutte_in_ordine(cerca):
    nomi, totale = await cerca("")
    assert totale == 6
    assert [n.split()[-1] for n in nomi] == ["Bassi", "Esposito", "Marino", "Neri", "Spazi", "Verdi"]


async def test_le_pagine_contano_anche_i_simili(cerca):
    tutti, totale = await cerca("Marinno")
    assert totale == len(tutti)
    prima, totale_1 = await cerca("Marinno", page=1, page_size=1)
    assert prima == tutti[:1] and totale_1 == totale
