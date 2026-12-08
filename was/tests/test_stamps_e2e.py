"""End-to-end through the real auth path: no dependency overrides at all.

dev login (session cookie) -> seeded store key issues a QR -> claim with the cookie ->
/api/me shows the stamp. The app is built from env (APP_ENV=dev, DEV_LOGIN_ENABLED=true)
against a file SQLite database migrated with Alembic, exactly as `create_app()` would run.
"""

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ssal_tamp.auth.deps import SESSION_COOKIE_NAME
from ssal_tamp.core import db as core_db
from ssal_tamp.core.config import get_settings
from ssal_tamp.scripts.seed import seed_demo_store

WAS_DIR = Path(__file__).resolve().parents[1]
SPA = "http://localhost:5173"


def _clear_caches() -> None:
    get_settings.cache_clear()
    core_db.get_sessionmaker.cache_clear()
    core_db.get_engine.cache_clear()


@pytest.fixture
async def dev_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[FastAPI]:
    url = f"sqlite+aiosqlite:///{(tmp_path / 'e2e.db').as_posix()}"
    for k, v in {
        "APP_ENV": "dev",
        "DEV_LOGIN_ENABLED": "true",
        "DATABASE_URL": url,
        "PUBLIC_BASE_URL": SPA,
        "ALLOWED_ORIGINS": "",
    }.items():
        monkeypatch.setenv(k, v)
    _clear_caches()

    cfg = Config(str(WAS_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(WAS_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", url)
    cfg.attributes["configure_logger"] = False
    # env.py uses asyncio.run(), so migrate from a worker thread.
    await asyncio.to_thread(command.upgrade, cfg, "head")

    from ssal_tamp.main import create_app

    app = create_app()
    assert app.dependency_overrides == {}
    try:
        yield app
    finally:
        await core_db.get_engine().dispose()
        monkeypatch.undo()
        _clear_caches()


async def test_dev_login_issue_and_claim_with_session_cookie(dev_app: FastAPI) -> None:
    store, store_key = await seed_demo_store(
        core_db.get_sessionmaker(), "E2E 카페", goal=2, cooldown_sec=0
    )
    transport = ASGITransport(app=dev_app)
    async with (
        AsyncClient(transport=transport, base_url="http://localhost:8000") as browser,
        AsyncClient(transport=transport, base_url="http://localhost:8000") as pos,
    ):
        # Customer: not logged in yet.
        assert (await browser.get("/api/auth/me")).status_code == 401

        # POS issues a QR with the seeded key (no cookie, no Origin needed).
        issued = await pos.post(
            "/api/store/qr-tokens?state=auto",
            json={"type": "accumulate", "count": 1},
            headers={"X-Store-Key": store_key},
        )
        assert issued.status_code == 201
        token = issued.json()["url"].rsplit("/c/", 1)[1]

        # Pre-login preview, then dev login (sets the HttpOnly session cookie).
        preview = await browser.get(f"/api/public/qr/{token}")
        assert preview.json()["store"]["public_id"] == store.public_id
        login = await browser.post(
            "/api/auth/dev/login",
            json={"kakao_id": "e2e-user", "nickname": "E2E"},
            headers={"Origin": SPA},
        )
        assert login.status_code == 200
        assert SESSION_COOKIE_NAME in browser.cookies
        me = (await browser.get("/api/auth/me")).json()
        assert me["nickname"] == "E2E"

        # Claim with the cookie.
        claim = await browser.post(
            "/api/stamps/claim", json={"token": token}, headers={"Origin": SPA}
        )
        assert claim.status_code == 200, claim.text
        assert claim.json() == {
            "store": {"public_id": store.public_id, "name": "E2E 카페"},
            "count": 1,
            "goal": 2,
            "coupon_issued": False,
        }

        # POS sees it claimed; customer sees the card.
        status = await pos.get(
            f"/api/store/qr-tokens/{issued.json()['id']}", headers={"X-Store-Key": store_key}
        )
        assert status.json()["status"] == "claimed"
        cards = (await browser.get("/api/me/stamp-cards")).json()
        assert [(c["store"]["public_id"], c["count"]) for c in cards] == [(store.public_id, 1)]

        # The POS client has no session: claiming there is 401, not someone else's stamp.
        token2 = (
            (
                await pos.post(
                    "/api/store/qr-tokens?state=auto",
                    json={"count": 1},
                    headers={"X-Store-Key": store_key},
                )
            )
            .json()["url"]
            .rsplit("/c/", 1)[1]
        )
        anon = await pos.post("/api/stamps/claim", json={"token": token2}, headers={"Origin": SPA})
        assert anon.status_code == 401
        assert anon.json()["error"]["code"] == "UNAUTHORIZED"
