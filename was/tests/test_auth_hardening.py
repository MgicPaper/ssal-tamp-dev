"""Security-review fixes: M1 (fail-closed APP_ENV), L3 (__Host- cookies),
I1 (absolute session lifetime), I3 is in test_csrf.py, I4 (settings bounds)."""

import logging
from datetime import timedelta
from http.cookies import SimpleCookie

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError
from sqlalchemy import select

from ssal_tamp.auth.session_service import SECURE_SESSION_COOKIE_NAME, SESSION_COOKIE_NAME
from ssal_tamp.core.config import Settings, get_settings, is_loopback_url
from ssal_tamp.core.security import generate_token, hash_token
from ssal_tamp.models import Session, User
from ssal_tamp.models.base import utcnow
from tests.auth_helpers import FakeKakao, build_app, client_for, make_settings

SECRETS = {
    "kakao_rest_api_key": "k",
    "kakao_client_secret": "c",
    "session_secret": "s" * 48,
}


def _session_cookie(res, name: str):
    for raw in res.headers.get_list("set-cookie"):
        c = SimpleCookie()
        c.load(raw)
        if name in c:
            return c[name]
    return None


# ------------------------------------------------------------------ M1: APP_ENV fail-closed


def test_app_env_defaults_to_prod(monkeypatch) -> None:
    monkeypatch.delenv("APP_ENV", raising=False)
    s = Settings(_env_file=None, public_base_url="https://stamp.example", **SECRETS)
    assert s.app_env == "prod"
    assert not s.docs_enabled
    assert s.secure_cookies
    assert s.csrf_trusted_origins == {"https://stamp.example"}


def test_missing_app_env_runs_prod_secret_checks(monkeypatch) -> None:
    monkeypatch.delenv("APP_ENV", raising=False)
    with pytest.raises(ValidationError, match="APP_ENV is not set"):
        Settings(_env_file=None, public_base_url="https://stamp.example")
    with pytest.raises(ValidationError, match="https in prod"):
        Settings(_env_file=None, public_base_url="http://stamp.example", **SECRETS)


def test_missing_app_env_never_mounts_dev_login(monkeypatch) -> None:
    monkeypatch.delenv("APP_ENV", raising=False)
    s = Settings(
        _env_file=None,
        public_base_url="https://stamp.example",
        dev_login_enabled=True,
        **SECRETS,
    )
    assert not s.dev_login_active


def _create_app(monkeypatch, **env):
    from ssal_tamp.main import create_app

    for k, v in env.items():
        monkeypatch.setenv(k, v)
    get_settings.cache_clear()
    try:
        return create_app()
    finally:
        get_settings.cache_clear()


@pytest.mark.parametrize(
    ("env", "docs"),
    [
        ({"APP_ENV": "dev"}, True),
        ({"APP_ENV": "test"}, False),
        (
            {
                "APP_ENV": "prod",
                "PUBLIC_BASE_URL": "https://stamp.example",
                "KAKAO_REST_API_KEY": "k",
                "KAKAO_CLIENT_SECRET": "c",
                "SESSION_SECRET": "s" * 48,
            },
            False,
        ),
    ],
)
async def test_docs_only_in_dev(monkeypatch, env, docs) -> None:
    app = _create_app(monkeypatch, **env)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        for path in ("/api/docs", "/api/openapi.json"):
            assert ((await c.get(path)).status_code == 200) is docs


@pytest.mark.parametrize(
    ("url", "loopback"),
    [
        ("http://localhost:5173", True),
        ("http://127.0.0.1:5173", True),
        ("http://[::1]:5173", True),
        ("https://localhost", True),
        ("http://192.168.0.5:5173", False),
        ("https://stamp.example", False),
        ("http://localhost.evil.com", False),
        ("http://127.0.0.1.nip.io", False),
        ("ftp://localhost", False),
        ("localhost", False),
    ],
)
def test_is_loopback_url(url, loopback) -> None:
    assert is_loopback_url(url) is loopback


@pytest.mark.parametrize(
    ("base", "mounted"),
    [
        ("http://localhost:5173", True),
        ("http://192.168.0.5:5173", False),
        ("https://staging.example", False),
    ],
)
async def test_dev_login_requires_loopback_and_warns(monkeypatch, caplog, base, mounted) -> None:
    caplog.set_level(logging.WARNING, logger="ssal_tamp.main")
    app = _create_app(monkeypatch, APP_ENV="dev", DEV_LOGIN_ENABLED="true", PUBLIC_BASE_URL=base)
    assert ("/api/auth/dev/login" in app.openapi()["paths"]) is mounted
    messages = " ".join(r.getMessage() for r in caplog.records)
    if mounted:
        assert "DEV LOGIN IS ENABLED" in messages
    else:
        assert "DEV LOGIN IS ENABLED" not in messages
        assert "ignored" in messages
    if not mounted:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
            res = await c.post(
                "/api/auth/dev/login", json={"kakao_id": "x"}, headers={"Origin": base}
            )
        assert res.status_code == 404


def test_dev_login_active_matrix() -> None:
    assert make_settings(app_env="dev", dev_login_enabled=True).dev_login_active
    assert not make_settings(app_env="dev", dev_login_enabled=False).dev_login_active
    assert not make_settings(app_env="test", dev_login_enabled=True).dev_login_active
    assert not make_settings(
        app_env="dev", dev_login_enabled=True, public_base_url="https://stamp.example"
    ).dev_login_active


# ------------------------------------------------------------------ L3: __Host- cookies


async def _make_session(sm, *, created_ago: timedelta, expires_in: timedelta) -> str:
    token = generate_token()
    now = utcnow()
    async with sm() as db:
        user = User(kakao_id=generate_token()[:20])
        db.add(user)
        await db.flush()
        db.add(
            Session(
                user_id=user.id,
                token_hash=hash_token(token),
                created_at=now - created_ago,
                expires_at=now + expires_in,
            )
        )
        await db.commit()
    return token


async def test_secure_mode_reads_only_host_prefixed_cookie(sessionmaker) -> None:
    s = make_settings(public_base_url="https://staging.example")
    token = await _make_session(
        sessionmaker, created_ago=timedelta(days=1), expires_in=timedelta(days=59)
    )
    app = build_app(sessionmaker, s, FakeKakao())
    async with client_for(app) as c:
        # A planted unprefixed cookie (MITM over http / sibling subdomain) is ignored.
        c.cookies.set(SESSION_COOKIE_NAME, token)
        assert (await c.get("/api/auth/me")).status_code == 401
        c.cookies.clear()
        c.cookies.set(SECURE_SESSION_COOKIE_NAME, token)
        assert (await c.get("/api/auth/me")).status_code == 200


async def test_http_dev_reads_only_unprefixed_cookie(sessionmaker) -> None:
    token = await _make_session(
        sessionmaker, created_ago=timedelta(days=1), expires_in=timedelta(days=59)
    )
    app = build_app(sessionmaker, make_settings(), FakeKakao())
    async with client_for(app) as c:
        c.cookies.set(SECURE_SESSION_COOKIE_NAME, token)
        assert (await c.get("/api/auth/me")).status_code == 401
        c.cookies.clear()
        c.cookies.set(SESSION_COOKIE_NAME, token)
        assert (await c.get("/api/auth/me")).status_code == 200


async def test_logout_secure_mode_revokes_prefixed_session(sessionmaker) -> None:
    s = make_settings(public_base_url="https://staging.example")
    token = await _make_session(
        sessionmaker, created_ago=timedelta(days=1), expires_in=timedelta(days=59)
    )
    app = build_app(sessionmaker, s, FakeKakao())
    async with client_for(app) as c:
        c.cookies.set(SECURE_SESSION_COOKIE_NAME, token)
        # CSRF trusted origins come from the env-built app, not the overridden settings.
        res = await c.post("/api/auth/logout", headers={"Origin": "http://localhost:5173"})
    assert res.status_code == 204
    assert _session_cookie(res, SECURE_SESSION_COOKIE_NAME)["max-age"] == "0"
    async with sessionmaker() as db:
        assert (await db.scalar(select(Session))).revoked_at is not None


# ------------------------------------------------------------------ I1: absolute lifetime


@pytest.fixture
async def dev_client(sessionmaker):
    app = build_app(sessionmaker, make_settings(), FakeKakao())
    async with client_for(app) as c:
        yield c


async def test_session_past_absolute_lifetime_rejected(dev_client, sessionmaker) -> None:
    # Refreshed recently (expires far in the future) but created 181 days ago.
    token = await _make_session(
        sessionmaker, created_ago=timedelta(days=181), expires_in=timedelta(days=50)
    )
    dev_client.cookies.set(SESSION_COOKIE_NAME, token)
    assert (await dev_client.get("/api/auth/me")).status_code == 401


async def test_refresh_never_extends_past_absolute_cap(dev_client, sessionmaker) -> None:
    token = await _make_session(
        sessionmaker, created_ago=timedelta(days=170), expires_in=timedelta(days=5)
    )
    dev_client.cookies.set(SESSION_COOKIE_NAME, token)
    res = await dev_client.get("/api/auth/me")
    assert res.status_code == 200
    async with sessionmaker() as db:
        sess = await db.scalar(select(Session))
    cap = sess.created_at + timedelta(days=180)
    assert sess.expires_at == cap  # not now + 60 days
    morsel = _session_cookie(res, SESSION_COOKIE_NAME)
    max_age = int(morsel["max-age"])
    assert 9 * 86400 < max_age <= 10 * 86400


async def test_no_refresh_once_at_cap(dev_client, sessionmaker) -> None:
    token = await _make_session(
        sessionmaker, created_ago=timedelta(days=175), expires_in=timedelta(days=5)
    )
    async with sessionmaker() as db:
        sess = await db.scalar(select(Session))
        sess.expires_at = sess.created_at + timedelta(days=180)
        await db.commit()
    dev_client.cookies.set(SESSION_COOKIE_NAME, token)
    res = await dev_client.get("/api/auth/me")
    assert res.status_code == 200
    assert _session_cookie(res, SESSION_COOKIE_NAME) is None  # nothing to extend


async def test_new_session_capped_when_absolute_shorter_than_ttl(sessionmaker) -> None:
    s = make_settings(session_ttl_days=60, session_absolute_days=7, app_env="dev")
    from ssal_tamp.auth.session_service import capped_expiry

    now = utcnow()
    assert capped_expiry(now, s, now) == now + timedelta(days=7)


# ------------------------------------------------------------------ I4: settings bounds


@pytest.mark.parametrize(
    ("field", "value", "ok"),
    [
        ("qr_token_ttl_seconds", 29, False),
        ("qr_token_ttl_seconds", 30, True),
        ("qr_token_ttl_seconds", 3600, True),
        ("qr_token_ttl_seconds", 3601, False),
        ("qr_token_ttl_seconds", 0, False),
        ("qr_token_ttl_seconds", -1, False),
        ("qr_issue_limit_per_hour", 0, False),
        ("qr_issue_limit_per_hour", 1, True),
        ("qr_issue_limit_per_hour", 10000, True),
        ("qr_issue_limit_per_hour", 10001, False),
        ("session_absolute_days", 0, False),
        ("session_absolute_days", 1, True),
    ],
)
def test_settings_bounds(field, value, ok) -> None:
    if ok:
        assert getattr(make_settings(**{field: value}), field) == value
    else:
        with pytest.raises(ValidationError, match=field):
            make_settings(**{field: value})


def test_settings_bounds_from_env(monkeypatch) -> None:
    monkeypatch.setenv("QR_TOKEN_TTL_SECONDS", "0")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)
