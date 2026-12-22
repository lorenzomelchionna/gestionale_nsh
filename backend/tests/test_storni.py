"""Correggere un incasso, un prelievo da un buono, un buono venduto.

Prima un errore in cassa restava per sempre: l'unica rotta era quella che
aggiunge. Quello che questi test fissano: uno storno è una riga in più, la
cassa e il magazzino tornano a posto, la visita si può incassare di nuovo, e
lo stesso errore non si corregge due volte.
"""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio
from sqlalchemy import select

from app.models.appointment import (
    Appointment, AppointmentOrigin, AppointmentService, AppointmentStatus,
)
from app.models.payment import Payment, PaymentMethod, PaymentType
from app.models.product import Product, ProductMovement
from tests.conftest import auth, giorno_lavorativo

pytestmark = pytest.mark.asyncio

PAG = "/api/admin/payments"
BUONI = "/api/admin/gift-cards"


@pytest_asyncio.fixture
async def visita(db, collaborator, service, other_client) -> Appointment:
    start = giorno_lavorativo(datetime.now(timezone.utc) + timedelta(days=1))
    a = Appointment(
        client_id=other_client.id, collaborator_id=collaborator.id,
        start_time=start, end_time=start + timedelta(hours=1),
        status=AppointmentStatus.confirmed, origin=AppointmentOrigin.salon,
    )
    db.add(a)
    await db.flush()
    db.add(AppointmentService(appointment_id=a.id, service_id=service.id, price_snapshot=50.0))
    await db.commit()
    return a


@pytest_asyncio.fixture
async def shampoo(db) -> Product:
    p = Product(name="Shampoo", purchase_price=5, sale_price=12, category="Cura", quantity=10)
    db.add(p)
    await db.commit()
    return p


@pytest.fixture
def api(client, admin_tokens):
    async def chiama(metodo, url, atteso=200, **corpo):
        r = await client.request(metodo, url, headers=auth(admin_tokens), json=corpo if metodo == "POST" else None)
        assert r.status_code == atteso, r.text
        return r.json()
    return chiama


async def _giacenza(session_factory, p):
    async with session_factory() as s:
        return (await s.get(Product, p.id)).quantity


async def _buono(api, importo=50, metodo="contanti", **altro):
    return await api("POST", BUONI, 201, amount=importo, recipient_name="Bea",
                     recipient_email="bea@example.com", payment_method=metodo, **altro)


def _incassa(a):
    return f"/api/admin/appointments/{a.id}/checkout"


class TestStornoIncasso:
    async def test_la_visita_si_incassa_di_nuovo(self, api, visita):
        await api("POST", _incassa(visita), method="contanti", amount=50)
        [p] = (await api("GET", PAG))["items"]
        storno = await api("POST", f"{PAG}/{p['id']}/reverse", 201, reason="era con carta")
        assert storno["amount"] == -50 and storno["reverses_payment_id"] == p["id"]
        assert storno["notes"] == "Storno: era con carta"

        a = await api("GET", f"/api/admin/appointments/{visita.id}")
        assert a["paid_amount"] is None and not a["settled"] and a["amount_due"] == 50

        a = await api("POST", _incassa(visita), method="carta", amount=50)
        assert (a["paid_amount"], a["paid_method"], a["settled"]) == (50, "carta", True)

        s = await api("GET", "/api/admin/dashboard/stats")
        assert (s["total_revenue"], s["cash_revenue"], s["card_revenue"]) == (50, 0, 50)
        righe = {r["id"]: r for r in (await api("GET", PAG))["items"]}
        assert righe[p["id"]]["reversed"] and not righe[storno["id"]]["reversed"]

    async def test_una_volta_sola(self, api, client, admin_tokens, visita):
        await api("POST", _incassa(visita), method="contanti", amount=50)
        [p] = (await api("GET", PAG))["items"]
        esiti = await asyncio.gather(*[
            client.post(f"{PAG}/{p['id']}/reverse", headers=auth(admin_tokens), json={"reason": "x"})
            for _ in range(3)
        ])
        assert sorted(r.status_code for r in esiti) == [201, 409, 409]
        storno = next(r.json() for r in esiti if r.status_code == 201)
        await api("POST", f"{PAG}/{storno['id']}/reverse", 400, reason="x")

    async def test_i_prodotti_tornano_a_magazzino(self, api, session_factory, visita, shampoo):
        riga = {"product_id": shampoo.id, "quantity": 3, "unit_price": 12}
        await api("POST", _incassa(visita), method="contanti", amount=50, products=[riga])
        assert await _giacenza(session_factory, shampoo) == 7
        per_tipo = {p["type"]: p for p in (await api("GET", PAG))["items"]}

        # Stornare i servizi non tocca il magazzino.
        await api("POST", f"{PAG}/{per_tipo['servizio']['id']}/reverse", 201, reason="x")
        assert await _giacenza(session_factory, shampoo) == 7
        await api("POST", f"{PAG}/{per_tipo['prodotto']['id']}/reverse", 201, reason="x")
        assert await _giacenza(session_factory, shampoo) == 10
        a = await api("GET", f"/api/admin/appointments/{visita.id}")
        assert a["products_paid_amount"] is None

    async def test_vendita_al_banco_mista(self, api, session_factory, shampoo):
        p = await api("POST", PAG, 201, amount=24, method="misto", type="prodotto",
                      cash_amount=10, card_amount=14,
                      products=[{"product_id": shampoo.id, "quantity": 2, "unit_price": 12}])
        s = await api("GET", "/api/admin/dashboard/stats")
        assert (s["cash_revenue"], s["card_revenue"], s["total_revenue"]) == (10, 14, 24)
        storno = await api("POST", f"{PAG}/{p['id']}/reverse", 201, reason="reso")
        assert (storno["cash_amount"], storno["card_amount"]) == (-10, -14)
        assert await _giacenza(session_factory, shampoo) == 10
        s = await api("GET", "/api/admin/dashboard/stats")
        assert (s["cash_revenue"], s["card_revenue"], s["total_revenue"]) == (0, 0, 0)

    async def test_motivo_obbligatorio_e_incasso_esistente(self, api):
        p = await api("POST", PAG, 201, amount=10, method="contanti")
        await api("POST", f"{PAG}/{p['id']}/reverse", 422, reason="  ")
        await api("POST", f"{PAG}/999/reverse", 404, reason="x")

    async def test_la_vendita_di_un_buono_si_annulla_dal_buono(self, api):
        b = await _buono(api)
        await api("POST", f"{PAG}/{b['payment_id']}/reverse", 400, reason="x")


class TestIncassoAMano:
    async def test_non_raddoppia_una_visita_incassata(self, api, visita):
        await api("POST", _incassa(visita), method="contanti", amount=50)
        await api("POST", PAG, 409, amount=50, method="contanti", appointment_id=visita.id)
        # Un prodotto comprato dopo invece sì.
        await api("POST", PAG, 201, amount=5, method="contanti", type="prodotto", appointment_id=visita.id)
        await api("POST", PAG, 400, amount=5, method="contanti", appointment_id=9999)

    @pytest.mark.parametrize("importo", [0, -5, 1e9])
    async def test_importi_impossibili(self, api, importo):
        await api("POST", PAG, 422, amount=importo, method="contanti")
        await api("POST", "/api/admin/expenses", 422, amount=importo, description="x",
                  category="Altro", date="2026-12-22")


class TestBuonoEVisita:
    async def test_il_buono_copre_una_parte(self, api, visita):
        b = await _buono(api, 30)
        await api("POST", f"{BUONI}/{b['id']}/redeem", amount=30, appointment_id=visita.id)
        a = await api("GET", f"/api/admin/appointments/{visita.id}")
        assert (a["gift_card_amount"], a["amount_due"], a["settled"]) == (30, 20, False)
        await api("POST", _incassa(visita), 400, method="contanti", amount=0)
        a = await api("POST", _incassa(visita), method="contanti", amount=20)
        assert (a["paid_amount"], a["amount_due"], a["settled"]) == (20, 0, True)

    async def test_il_buono_copre_tutto(self, api, visita, session_factory, shampoo):
        b = await _buono(api, 80)
        await api("POST", f"{BUONI}/{b['id']}/redeem", amount=50, appointment_id=visita.id)
        riga = {"product_id": shampoo.id, "quantity": 1, "unit_price": 12}
        a = await api("POST", _incassa(visita), method="carta", amount=0, products=[riga])
        assert a["status"] == "completed" and a["settled"]
        assert (a["paid_amount"], a["products_paid_amount"]) == (None, 12)
        # Il secondo clic non vende un altro shampoo.
        await api("POST", _incassa(visita), 409, method="carta", amount=0, products=[riga])
        assert await _giacenza(session_factory, shampoo) == 9

    async def test_importo_zero_senza_buono(self, api, visita):
        await api("POST", _incassa(visita), 400, method="contanti", amount=0)

    async def test_prelievo_stornato(self, api, visita):
        b = await _buono(api, 50)
        b = await api("POST", f"{BUONI}/{b['id']}/redeem", amount=50, appointment_id=visita.id)
        assert b["status"] == "esaurita"
        url = f"{BUONI}/{b['id']}/redemptions/{b['redemptions'][0]['id']}/reverse"
        b = await api("POST", url, reason="visita sbagliata")
        assert (b["balance"], b["status"]) == (50, "attiva")
        assert [(r["amount"], r["reversed"]) for r in b["redemptions"]] == [(50, True), (-50, False)]
        a = await api("GET", f"/api/admin/appointments/{visita.id}")
        assert (a["gift_card_amount"], a["amount_due"], a["settled"]) == (0, 50, False)
        await api("POST", url, 409)
        await api("POST", f"{BUONI}/{b['id']}/redemptions/{b['redemptions'][1]['id']}/reverse", 400)

    async def test_prelievo_di_un_altro_buono(self, api):
        b, altro = await _buono(api), await _buono(api)
        b = await api("POST", f"{BUONI}/{b['id']}/redeem", amount=5)
        await api("POST", f"{BUONI}/{altro['id']}/redemptions/{b['redemptions'][0]['id']}/reverse", 404)


class TestRimborsoDelBuono:
    async def test_esce_dalla_cassa(self, api, other_client):
        b = await _buono(api, 50, purchaser_client_id=other_client.id)
        await api("POST", f"{BUONI}/{b['id']}/redeem", amount=20)
        await api("POST", f"{BUONI}/{b['id']}/cancel", 400, refund_amount=31, refund_method="carta")
        await api("POST", f"{BUONI}/{b['id']}/cancel", 422, refund_amount=30)
        b = await api("POST", f"{BUONI}/{b['id']}/cancel", refund_amount=30, refund_method="carta")
        assert (b["status"], b["refund_amount"], b["balance"]) == ("annullata", 30, 30)

        s = await api("GET", "/api/admin/dashboard/stats")
        assert (s["cash_revenue"], s["card_revenue"], s["gift_card_revenue"]) == (50, -30, 20)
        uscita = (await api("GET", PAG))["items"][0]
        assert (uscita["amount"], uscita["type"], uscita["client_id"]) == (-30, "gift card", other_client.id)
        await api("POST", f"{PAG}/{uscita['id']}/reverse", 400, reason="x")
        await api("POST", f"{BUONI}/{b['id']}/redemptions/{b['redemptions'][0]['id']}/reverse", 400)

    async def test_senza_rimborso(self, api):
        b = await _buono(api)
        b = await api("POST", f"{BUONI}/{b['id']}/cancel", reason="perso")
        assert b["refund_amount"] is None
        assert len((await api("GET", PAG))["items"]) == 1


async def test_chi_ha_comprato_al_banco_riceve_i_messaggi(api, other_client, shampoo):
    p = await api("POST", PAG, 201, amount=12, method="contanti", type="prodotto", client_id=other_client.id,
                  products=[{"product_id": shampoo.id, "quantity": 1, "unit_price": 12}])
    filtro = {"type": "product_buyers", "product_id": shampoo.id}

    async def chi():
        corpo = await api("POST", "/api/admin/messaging/preview", filter=filtro, subject="x", body="x")
        return corpo["count"]
    assert await chi() == 1
    await api("POST", f"{PAG}/{p['id']}/reverse", 201, reason="reso")
    assert await chi() == 0


async def test_il_codice_del_buono_non_va_nei_log(api, caplog):
    b = await _buono(api)
    with caplog.at_level("INFO", logger="nsh.accessi"):
        await api("GET", f"{BUONI}/by-code/{b['code']}")
    scritti = " ".join(str(r.__dict__) for r in caplog.records)
    assert "/by-code/***" in scritti and b["code"] not in scritti
