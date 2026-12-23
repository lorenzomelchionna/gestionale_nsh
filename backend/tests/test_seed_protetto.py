"""`seed.py` cancella tutte le tabelle: non deve poterlo fare sul database sbagliato.

Prima partiva su qualunque `DATABASE_URL` ci fosse nell'ambiente. Con il tunnel
di Railway aperto, la produzione risponde su localhost.
"""
import pytest

import bootstrap
import seed
from app.config import settings
from app.models.client import Client

LOCALE = "postgresql+asyncpg://nsh:x@localhost:5433/new_style_hair"


@pytest.mark.parametrize("url, ambiente, si_puo", [
    (LOCALE, "development", True),
    ("postgresql+asyncpg://nsh:x@db:5432/new_style_hair", "development", True),
    (LOCALE, "production", False),
    ("postgresql+asyncpg://u:x@qualcosa.proxy.rlwy.net:1234/new_style_hair", "development", False),
    ("postgresql+asyncpg://postgres:x@localhost:5555/railway", "development", False),
])
def test_dove_si_puo_usare(url, ambiente, si_puo):
    assert (seed.rifiuto(url, ambiente) is None) is si_puo


@pytest.mark.asyncio
async def test_con_dei_clienti_dentro_vuole_il_nome(db, engine, monkeypatch):
    db.add(Client(first_name="Maria", last_name="Rossi"))
    await db.commit()
    monkeypatch.setattr(seed, "engine", engine)
    monkeypatch.setattr(settings, "DATABASE_URL", LOCALE)
    monkeypatch.setattr(settings, "APP_ENV", "development")
    monkeypatch.setattr("sys.stdin.isatty", lambda: False, raising=False)

    for argomenti in ([], ["--cancella"], ["--cancella", "un_altro"]):
        with pytest.raises(SystemExit, match="non ho toccato niente"):
            await seed.controlla(argomenti)
    await seed.controlla(["--cancella", "new_style_hair"])


@pytest.mark.asyncio
async def test_gli_account_demo_non_nascono_in_produzione(session_factory, monkeypatch, capsys):
    chiamate = []

    async def finto(*a):
        return None

    async def demo(db):
        chiamate.append("demo")
    monkeypatch.setattr(bootstrap, "AsyncSessionLocal", session_factory)
    monkeypatch.setattr(bootstrap, "ensure_admin", finto)
    monkeypatch.setattr(bootstrap, "ensure_booking_config", finto)
    monkeypatch.setattr(bootstrap, "seed_demo", demo)
    monkeypatch.setenv("SEED_DEMO", "true")

    monkeypatch.setattr(bootstrap.settings, "APP_ENV", "production")
    await bootstrap.bootstrap()
    assert chiamate == [] and "SEED_DEMO ignorato" in capsys.readouterr().out
    monkeypatch.setattr(bootstrap.settings, "APP_ENV", "development")
    await bootstrap.bootstrap()
    assert chiamate == ["demo"]
