"""La dashboard mostra anche i periodi passati, non solo quello in corso.

Fino al 2026-12-14 `GET /dashboard/stats` sapeva solo «oggi», «questa
settimana», «questo mese», «quest'anno»: per vedere com'era andato novembre
non c'era modo. Ora accetta `data`, un giorno qualunque del periodo, e
risponde per il giorno, la settimana (lunedì–domenica), il mese o l'anno che
lo contiene. Un periodo passato si conta per intero, fino all'ultimo giorno.

L'orologio è fermo a mercoledì 10 dicembre 2026, 10:00 a Roma.
"""
from datetime import date, datetime, timezone

import pytest
from sqlalchemy import select

from app.models.client import Client
from app.models.expense import Expense
from app.models.payment import Payment, PaymentMethod
from app.utils.tempo import SALONE

pytestmark = pytest.mark.asyncio

ADESSO_FINTO = datetime(2026, 12, 10, 9, 0, tzinfo=timezone.utc)  # 10:00 a Roma
STATS = "/api/admin/dashboard/stats"


@pytest.fixture(autouse=True)
def orologio_fisso(monkeypatch):
    import app.utils.tempo as tempo
    import app.api.admin.dashboard as dashboard
    monkeypatch.setattr(tempo, "adesso", lambda: ADESSO_FINTO)
    monkeypatch.setattr(dashboard, "adesso", lambda: ADESSO_FINTO)


def _h(tokens):
    return {"Authorization": f"Bearer {tokens['access_token']}"}


async def _incasso(db, client_account, giorno: date, ora: int, importo: float):
    cliente = (await db.execute(
        select(Client).where(Client.account_id == client_account.id)
    )).scalar_one()
    db.add(Payment(
        client_id=cliente.id, amount=importo, method=PaymentMethod.card,
        date=datetime(giorno.year, giorno.month, giorno.day, ora, tzinfo=SALONE),
    ))
    await db.commit()


async def _stats(client, tokens, period, data=None):
    params = {"period": period}
    if data:
        params["data"] = data
    resp = await client.get(STATS, headers=_h(tokens), params=params)
    assert resp.status_code == 200, resp.text
    return resp.json()


async def test_senza_data_resta_il_periodo_in_corso(client, admin_tokens):
    s = await _stats(client, admin_tokens, "month")
    assert (s["dal"], s["al"], s["in_corso"]) == ("2026-12-01", "2026-12-31", True)


@pytest.mark.parametrize("period, data, dal, al", [
    ("today", "2026-11-18", "2026-11-18", "2026-11-18"),
    ("week", "2026-11-18", "2026-11-16", "2026-11-22"),   # mercoledì → lun–dom
    ("month", "2026-02-10", "2026-02-01", "2026-02-28"),
    ("month", "2024-02-10", "2024-02-01", "2024-02-29"),   # bisestile
    ("year", "2025-06-01", "2025-01-01", "2025-12-31"),
])
async def test_estremi_del_periodo(client, admin_tokens, period, data, dal, al):
    s = await _stats(client, admin_tokens, period, data)
    assert (s["dal"], s["al"], s["in_corso"]) == (dal, al, False)


async def test_mese_passato_contato_per_intero(client, db, admin_tokens, client_account):
    await _incasso(db, client_account, date(2026, 11, 1), 9, 10.0)    # primo giorno
    await _incasso(db, client_account, date(2026, 11, 30), 18, 20.0)  # ultimo, di sera
    await _incasso(db, client_account, date(2026, 12, 1), 9, 99.0)    # mese dopo: fuori
    await _incasso(db, client_account, date(2026, 10, 31), 18, 99.0)  # mese prima: fuori
    db.add(Expense(amount=5.0, category="altro", description="x", date=date(2026, 11, 30)))
    await db.commit()

    s = await _stats(client, admin_tokens, "month", "2026-11-15")
    assert s["total_revenue"] == pytest.approx(30.0)
    assert s["total_expenses"] == pytest.approx(5.0)
    assert s["net_margin"] == pytest.approx(25.0)


async def test_anno_passato_non_usa_quello_in_corso(client, db, admin_tokens, client_account):
    """Il bug di prima: con «Anno» le frecce cambiavano i grafici, ma i numeri
    in alto restavano dell'anno in corso."""
    await _incasso(db, client_account, date(2025, 7, 1), 10, 40.0)
    await _incasso(db, client_account, date(2026, 7, 1), 10, 70.0)
    assert (await _stats(client, admin_tokens, "year", "2025-01-01"))["total_revenue"] == pytest.approx(40.0)
    assert (await _stats(client, admin_tokens, "year"))["total_revenue"] == pytest.approx(70.0)


async def test_settimana_in_corso_resta_fino_ad_adesso(client, db, admin_tokens, client_account):
    """Nel periodo in corso, quello che non è ancora successo non conta."""
    await _incasso(db, client_account, date(2026, 12, 8), 10, 15.0)   # lunedì
    await _incasso(db, client_account, date(2026, 12, 12), 10, 99.0)  # sabato: futuro
    s = await _stats(client, admin_tokens, "week", "2026-12-09")
    assert s["in_corso"] is True
    assert s["total_revenue"] == pytest.approx(15.0)


async def test_periodo_futuro_rifiutato(client, admin_tokens):
    resp = await client.get(STATS, headers=_h(admin_tokens),
                            params={"period": "today", "data": "2026-12-11"})
    assert resp.status_code == 400


async def test_grafico_dei_30_giorni_fino_a_una_data(client, db, admin_tokens, client_account):
    await _incasso(db, client_account, date(2026, 11, 30), 18, 20.0)  # ultimo giorno: dentro
    await _incasso(db, client_account, date(2026, 11, 1), 9, 10.0)    # 30° giorno: dentro
    await _incasso(db, client_account, date(2026, 10, 31), 9, 99.0)   # 31°: fuori
    await _incasso(db, client_account, date(2026, 12, 1), 9, 99.0)    # dopo: fuori
    resp = await client.get("/api/admin/dashboard/revenue-chart", headers=_h(admin_tokens),
                            params={"days": 30, "fino_al": "2026-11-30"})
    assert resp.status_code == 200
    assert {r["date"]: r["total"] for r in resp.json()} == {"2026-11-01": 10.0, "2026-11-30": 20.0}
