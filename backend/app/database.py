from sqlalchemy import DDL, event
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine, async_sessionmaker
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.pool import NullPool
from app.config import settings

# Un errore SQL riporta i valori della query, cioè dati di clienti, e da lì
# finirebbero nei log e in Sentry. In sviluppo invece servono.
NASCONDI_VALORI = settings.APP_ENV != "development"

engine = create_async_engine(
    settings.DATABASE_URL,
    hide_parameters=NASCONDI_VALORI,
    echo=settings.APP_ENV == "development",
    pool_pre_ping=True,
)

AsyncSessionLocal = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


def create_task_session_factory():
    """
    Build a throwaway engine + sessionmaker for a single Celery task run.

    Celery tasks spin up a fresh asyncio event loop per execution. The global
    `engine` pools connections bound to the loop that created them, so reusing
    it across runs raises "Event loop is closed" / "attached to a different
    loop". A NullPool engine opens (and closes) a connection within the current
    loop, avoiding cross-loop reuse. Caller must `await engine.dispose()`.
    """
    task_engine = create_async_engine(
        settings.DATABASE_URL,
        hide_parameters=NASCONDI_VALORI,
        poolclass=NullPool,
    )
    factory = async_sessionmaker(
        task_engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )
    return task_engine, factory


class Base(DeclarativeBase):
    pass


# Le estensioni della ricerca clienti, per chi crea lo schema senza Alembic
# (i test e `seed.py`). In produzione le attiva la migration `d2f6a8c1e473`.
for _estensione in ("pg_trgm", "unaccent"):
    event.listen(Base.metadata, "before_create", DDL(f"CREATE EXTENSION IF NOT EXISTS {_estensione}"))


async def get_db() -> AsyncSession:
    async with AsyncSessionLocal() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
