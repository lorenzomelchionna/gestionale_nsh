"""Un codice per operazione: la risposta persa e il secondo tocco."""
import asyncio

import pytest
from sqlalchemy import func, select

from app.models.appointment import Appointment
from app.models.payment import Payment
from app.models.product import Product, ProductMovement
from tests.conftest import auth

pytestmark = pytest.mark.asyncio


def _h(tokens, codice=None):
    return {**auth(tokens), **({"X-Operazione": codice} if codice else {})}


async def _quanti(db, modello):
    return (await db.execute(select(func.count()).select_from(modello))).scalar_one()


@pytest.fixture
async def shampoo(db):
    p = Product(name="Shampoo", category="Cura", quantity=10, sale_price=12, purchase_price=5, is_active=True)
    db.add(p)
    await db.commit()
    return p


async def test_la_vendita_ripetuta_e_una_sola(client, db, admin_tokens, shampoo):
    corpo = {"amount": 12, "method": "contanti", "type": "prodotto",
             "products": [{"product_id": shampoo.id, "quantity": 1, "unit_price": 12}]}
    r1, r2 = await asyncio.gather(*(
        client.post("/api/admin/payments", json=corpo, headers=_h(admin_tokens, "abc")) for _ in range(2)))
    assert (r1.status_code, r2.status_code) == (201, 201), (r1.text, r2.text)
    assert r1.json()["id"] == r2.json()["id"]
    await db.refresh(shampoo)
    assert (await _quanti(db, Payment), shampoo.quantity) == (1, 9)
    # Un codice nuovo, o nessuno, è un'altra vendita.
    for codice in ("def", None):
        assert (await client.post("/api/admin/payments", json=corpo, headers=_h(admin_tokens, codice))).status_code == 201
    assert await _quanti(db, Payment) == 3


async def test_carico_ripetuto_e_rifiuto_da_riprovare(client, db, admin_tokens, shampoo):
    url = "/api/admin/products/movements"
    troppi = {"product_id": shampoo.id, "type": "scarico", "quantity": 99}
    r = await client.post(url, json=troppi, headers=_h(admin_tokens, "x"))
    assert r.status_code == 400
    # Il rifiuto non consuma il codice.
    for _ in range(2):
        r = await client.post(url, json={**troppi, "quantity": 2}, headers=_h(admin_tokens, "x"))
        assert r.status_code == 201, r.text
    await db.refresh(shampoo)
    assert (await _quanti(db, ProductMovement), shampoo.quantity) == (1, 8)


async def test_appuntamento_ripetuto_e_dopo_un_accavallamento(
    client, db, admin_tokens, collab_tokens, other_client, collaborator, service,
):
    corpo = {"client_id": other_client.id, "collaborator_id": collaborator.id, "service_ids": [service.id],
             "start_time": "2027-03-02T10:00:00", "end_time": "2027-03-02T11:00:00"}
    url = "/api/admin/appointments"
    ids = {(await client.post(url, json=corpo, headers=_h(admin_tokens, "a"))).json()["id"] for _ in range(2)}
    assert len(ids) == 1
    # Sopra un'altra: il 409 non consuma il codice, chi insiste lo rimanda.
    r = await client.post(url, json=corpo, params={"controlla_sovrapposizioni": True}, headers=_h(admin_tokens, "b"))
    assert r.status_code == 409
    r = await client.post(url, json=corpo, headers=_h(admin_tokens, "b"))
    assert r.status_code == 201 and await _quanti(db, Appointment) == 2
    # Il codice di un'altra persona non apre il suo appuntamento.
    r = await client.post(url, json=corpo, headers=_h(collab_tokens, "a"))
    assert r.status_code == 409
