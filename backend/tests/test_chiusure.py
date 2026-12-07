"""Giorni di chiusura per il calendario di tutto lo staff.

Fino al 2026-12-07 la configurazione delle prenotazioni la leggeva solo un
admin, e il calendario di un collaboratore ripiegava sui default: domenica e
lunedì chiusi, nessuna ferie, nessun festivo. Quindi lasciava prenotare a
salone chiuso. Qui si tiene fermo che:
  - il collaboratore riceve le chiusure vere;
  - riceve **solo** quelle, non il resto della configurazione;
  - senza configurazione valgono i default, senza crearla.
"""
from sqlalchemy import func, select

from app.models.booking_config import BookingConfig
from tests.conftest import auth

CHIUSURE = "/api/admin/settings/chiusure"


async def test_collaboratore_vede_le_chiusure_vere(client, db, collab_tokens, booking_config):
    booking_config.closed_weekdays = [0]
    booking_config.closed_dates = [{"dal": "2026-12-24", "al": "2026-12-27", "nota": "Natale"}]
    await db.commit()

    resp = await client.get(CHIUSURE, headers=auth(collab_tokens))

    assert resp.status_code == 200
    assert resp.json() == {
        "closed_weekdays": [0],
        "closed_dates": [{"dal": "2026-12-24", "al": "2026-12-27", "nota": "Natale"}],
    }


async def test_solo_le_chiusure(client, collab_tokens, booking_config):
    """Testi WhatsApp e regole di prenotazione restano da admin."""
    resp = await client.get(CHIUSURE, headers=auth(collab_tokens))
    assert set(resp.json()) == {"closed_weekdays", "closed_dates"}


async def test_anche_l_admin(client, admin_tokens, booking_config):
    resp = await client.get(CHIUSURE, headers=auth(admin_tokens))
    assert resp.status_code == 200


async def test_senza_token_rifiutato(client):
    resp = await client.get(CHIUSURE)
    assert resp.status_code in (401, 403)


async def test_senza_configurazione_default_e_niente_scritto(client, db, collab_tokens):
    resp = await client.get(CHIUSURE, headers=auth(collab_tokens))
    assert resp.json() == {"closed_weekdays": [0, 1], "closed_dates": []}
    assert await db.scalar(select(func.count()).select_from(BookingConfig)) == 0


async def test_configurazione_intera_resta_da_admin(client, collab_tokens, booking_config):
    resp = await client.get("/api/admin/settings/booking", headers=auth(collab_tokens))
    assert resp.status_code == 403
