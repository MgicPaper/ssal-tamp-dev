import os

# Keep tests independent of any developer .env / MySQL instance. APP_ENV is set
# explicitly: the code default is "prod" (fail closed).
os.environ["APP_ENV"] = "test"
os.environ["PUBLIC_BASE_URL"] = "http://localhost:5173"
os.environ["DEV_LOGIN_ENABLED"] = "false"
os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///:memory:"

from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from sqlalchemy.pool import StaticPool

from ssal_tamp.core.db import make_sessionmaker
from ssal_tamp.models import Base


@pytest.fixture
async def engine() -> AsyncIterator[AsyncEngine]:
    from sqlalchemy import event
    from sqlalchemy.ext.asyncio import create_async_engine

    eng = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )

    @event.listens_for(eng.sync_engine, "connect")
    def _fk_on(dbapi_conn, _):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield eng
    await eng.dispose()


@pytest.fixture
def sessionmaker(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return make_sessionmaker(engine)


@pytest.fixture
async def client() -> AsyncIterator[AsyncClient]:
    from ssal_tamp.main import app

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c
