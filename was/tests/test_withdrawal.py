"""Account withdrawal (I2 option B), Kakao unlink, unlink webhook, LAN dev login."""

import logging
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select

from ssal_tamp.auth.session_service import SESSION_COOKIE_NAME
from ssal_tamp.auth.withdrawal import kakao_ref
from ssal_tamp.core.config import get_settings, is_private_network_url
from ssal_tamp.core.security import generate_token, hash_token
from ssal_tamp.models import (
    Coupon,
    QrToken,
    Session,
    StampCard,
    StampLog,
    Store,
    StoreKey,
    StoreMember,
    User,
)
from ssal_tamp.models.base import utcnow
from tests.auth_helpers import SAFE_HEADERS, FakeKakao, build_app, client_for, make_settings

ADMIN_KEY = "admin-key-SECRET-123"
WEBHOOK = "/api/auth/kakao/unlink-webhook"


@pytest.fixture
def kakao() -> FakeKakao:
    return FakeKakao()


@pytest.fixture
def settings():
    return make_settings(kakao_admin_key=ADMIN_KEY)


@pytest.fixture
async def ac(sessionmaker, settings, kakao):
    app = build_app(sessionmaker, settings, kakao)
    async with client_for(app) as c:
        yield c


async def kakao_login(ac) -> str:
    res = await ac.get("/api/auth/kakao/login", params={"next": "/"})
    state = parse_qs(urlsplit(res.headers["location"]).query)["state"][0]
    res = await ac.get("/api/auth/kakao/callback", params={"code": "c", "state": state})
    assert res.status_code == 302
    me = await ac.get("/api/auth/me")
    assert me.status_code == 200
    return me.json()["id"]


async def seed_activity(sm, user_id: str) -> None:
    """A store with a used QR token, a stamp log, a stamp card and a coupon."""
    async with sm() as db:
        store = Store(name="cafe")
        db.add(store)
        await db.flush()
        qr = QrToken(
            token_hash=hash_token(generate_token()),
            store_id=store.id,
            expires_at=utcnow() + timedelta(minutes=5),
            used_at=utcnow(),
            used_by=user_id,
            state="manual",
            issued_by_user_id=user_id,
        )
        db.add(qr)
        await db.flush()
        db.add(StampLog(user_id=user_id, store_id=store.id, qr_token_id=qr.id))
        db.add(StampCard(user_id=user_id, store_id=store.id, count=7))
        db.add(Coupon(user_id=user_id, store_id=store.id))
        await db.commit()


async def count(sm, model, **where) -> int:
    async with sm() as db:
        stmt = select(func.count()).select_from(model)
        for k, v in where.items():
            stmt = stmt.where(getattr(model, k) == v)
        return await db.scalar(stmt)


# ------------------------------------------------------------------ withdraw


async def test_withdraw_full_flow(ac, sessionmaker, kakao, caplog) -> None:
    caplog.set_level(logging.DEBUG)
    user_id = await kakao_login(ac)
    await seed_activity(sessionmaker, user_id)
    # A second session (another device) must be revoked too.
    async with sessionmaker() as db:
        db.add(
            Session(
                user_id=user_id,
                token_hash=hash_token("other-device"),
                expires_at=utcnow() + timedelta(days=30),
            )
        )
        await db.commit()

    res = await ac.post("/api/me/withdraw", json={"confirm": True}, headers=SAFE_HEADERS)
    assert res.status_code == 204
    assert res.content == b""
    assert f"{SESSION_COOKIE_NAME}=" in res.headers["set-cookie"]
    assert "max-age=0" in res.headers["set-cookie"].lower()

    async with sessionmaker() as db:
        user = await db.get(User, user_id)
        sessions = (await db.scalars(select(Session).where(Session.user_id == user_id))).all()
        log = await db.scalar(select(StampLog))
        qr = await db.scalar(select(QrToken))
    assert user.kakao_id.startswith("deleted:") and "4242" not in user.kakao_id
    assert user.nickname is None and user.deleted_at is not None
    assert sessions and all(s.revoked_at is not None for s in sessions)
    assert await count(sessionmaker, StampCard, user_id=user_id) == 0
    assert await count(sessionmaker, Coupon, user_id=user_id) == 0
    # Ledger rows stay, attached to the anonymous tombstone user.
    assert log.user_id == user_id and qr.used_by == user_id

    # Kakao unlink called with the admin key, form body, original id.
    unlink = [r for r in kakao.requests if r.url.path == "/v1/user/unlink"]
    assert len(unlink) == 1
    assert unlink[0].method == "POST"
    assert unlink[0].headers["authorization"] == f"KakaoAK {ADMIN_KEY}"
    assert parse_qs(unlink[0].content.decode()) == {
        "target_id_type": ["user_id"],
        "target_id": ["4242"],
    }
    # Log hygiene: no admin key, no raw kakao id.
    logs = " ".join(r.getMessage() for r in caplog.records if r.name.startswith("ssal_tamp"))
    assert ADMIN_KEY not in logs
    assert "4242" not in logs.replace(kakao_ref("4242"), "")
    assert "user withdrawn" in logs
    assert ADMIN_KEY not in caplog.text  # not even in third-party (httpx) logs

    assert (await ac.get("/api/auth/me")).status_code == 401


async def test_relogin_creates_new_user_without_old_data(ac, sessionmaker) -> None:
    old_id = await kakao_login(ac)
    await seed_activity(sessionmaker, old_id)
    res = await ac.post("/api/me/withdraw", json={"confirm": True}, headers=SAFE_HEADERS)
    assert res.status_code == 204

    new_id = await kakao_login(ac)
    assert new_id != old_id
    assert await count(sessionmaker, StampCard, user_id=new_id) == 0
    assert await count(sessionmaker, Coupon, user_id=new_id) == 0
    cards = await ac.get("/api/me/stamp-cards")
    coupons = await ac.get("/api/me/coupons")
    assert cards.status_code == 200 and cards.json() == []
    assert coupons.status_code == 200 and coupons.json() == []
    async with sessionmaker() as db:
        old = await db.get(User, old_id)
    assert old.deleted_at is not None  # still withdrawn, never reactivated


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"confirm": False},
        {"confirm": "true"},
        {"confirm": 1},
        {"confirm": None},
        {"confirm": True, "extra": 1},
    ],
)
async def test_withdraw_requires_explicit_confirm(ac, sessionmaker, body) -> None:
    user_id = await kakao_login(ac)
    res = await ac.post("/api/me/withdraw", json=body, headers=SAFE_HEADERS)
    assert res.status_code == 422
    assert res.json()["error"]["code"] == "VALIDATION_ERROR"
    async with sessionmaker() as db:
        assert (await db.get(User, user_id)).deleted_at is None


async def test_withdraw_requires_login(ac) -> None:
    res = await ac.post("/api/me/withdraw", json={"confirm": True}, headers=SAFE_HEADERS)
    assert res.status_code == 401


async def test_withdraw_is_csrf_protected(ac, sessionmaker) -> None:
    user_id = await kakao_login(ac)
    res = await ac.post(
        "/api/me/withdraw", json={"confirm": True}, headers={"Origin": "https://evil.example"}
    )
    assert res.status_code == 403
    assert res.json()["error"]["code"] == "CSRF_REJECTED"
    async with sessionmaker() as db:
        assert (await db.get(User, user_id)).deleted_at is None


@pytest.mark.parametrize("failure", ["http500", "network"])
async def test_unlink_failure_does_not_undo_withdrawal(
    ac, sessionmaker, kakao, caplog, failure
) -> None:
    user_id = await kakao_login(ac)
    if failure == "http500":
        kakao.unlink_status = 500
    else:
        kakao.raise_network = True
    caplog.set_level(logging.WARNING)
    res = await ac.post("/api/me/withdraw", json={"confirm": True}, headers=SAFE_HEADERS)
    assert res.status_code == 204
    async with sessionmaker() as db:
        assert (await db.get(User, user_id)).deleted_at is not None
    logs = " ".join(r.getMessage() for r in caplog.records if r.name.startswith("ssal_tamp"))
    assert "Kakao unlink failed" in logs and ADMIN_KEY not in logs


async def test_unlink_skipped_without_admin_key(sessionmaker, kakao, caplog) -> None:
    app = build_app(sessionmaker, make_settings(kakao_admin_key=""), kakao)
    caplog.set_level(logging.WARNING)
    async with client_for(app) as c:
        user_id = await kakao_login(c)
        res = await c.post("/api/me/withdraw", json={"confirm": True}, headers=SAFE_HEADERS)
    assert res.status_code == 204
    assert not [r for r in kakao.requests if r.url.path == "/v1/user/unlink"]
    assert "KAKAO_ADMIN_KEY is empty" in caplog.text
    async with sessionmaker() as db:
        assert (await db.get(User, user_id)).deleted_at is not None


# ------------------------------------------------------------------ store membership


@pytest.mark.parametrize("path", ["self", "webhook"])
async def test_withdraw_removes_memberships_but_keeps_store_keys(ac, sessionmaker, path) -> None:
    owner_id = await kakao_login(ac)
    key = "sk_live_" + generate_token()
    async with sessionmaker() as db:
        owned, staffed = Store(name="owned"), Store(name="staffed")
        other = User(kakao_id="other-owner")
        db.add_all([owned, staffed, other])
        await db.flush()
        db.add(StoreKey(store_id=owned.id, key_hash=hash_token(key)))
        db.add(StoreMember(user_id=owner_id, store_id=owned.id, role="owner"))
        db.add(StoreMember(user_id=owner_id, store_id=staffed.id, role="staff"))
        db.add(StoreMember(user_id=other.id, store_id=owned.id, role="owner"))
        await db.commit()
    admin_url = f"/api/admin/stores/{owned.public_id}/keys"
    assert (await ac.get(admin_url)).status_code == 200

    if path == "self":
        res = await ac.post("/api/me/withdraw", json={"confirm": True}, headers=SAFE_HEADERS)
        assert res.status_code == 204
    else:
        res = await ac.post(WEBHOOK, data={"user_id": "4242"}, headers=auth())
        assert res.status_code == 200

    assert await count(sessionmaker, StoreMember, user_id=owner_id) == 0
    assert await count(sessionmaker, StoreMember, user_id=other.id) == 1
    async with sessionmaker() as db:
        row = await db.scalar(select(StoreKey).where(StoreKey.store_id == owned.id))
    assert row.revoked_at is None

    res = await ac.post(
        "/api/store/qr-tokens?state=auto",
        json={},
        headers={**SAFE_HEADERS, "X-Store-Key": key},
    )
    assert res.status_code == 201, res.text

    new_id = await kakao_login(ac)
    assert new_id != owner_id
    res = await ac.get(admin_url)
    assert res.status_code == 404
    assert res.json()["error"]["code"] == "NOT_FOUND"
    assert (await ac.get("/api/admin/stores")).json() == []


# ------------------------------------------------------------------ unlink webhook


def auth(key: str = ADMIN_KEY) -> dict[str, str]:
    return {"Authorization": f"KakaoAK {key}"}


async def test_webhook_post_form_withdraws_user(ac, sessionmaker, kakao) -> None:
    user_id = await kakao_login(ac)
    await seed_activity(sessionmaker, user_id)
    kakao.requests.clear()
    # No Origin header at all: exact path is CSRF-exempt (server to server).
    res = await ac.post(
        WEBHOOK,
        data={"app_id": "123", "user_id": "4242", "referrer_type": "UNLINK_FROM_APPS"},
        headers=auth(),
    )
    assert res.status_code == 200
    async with sessionmaker() as db:
        user = await db.get(User, user_id)
    assert user.deleted_at is not None and user.kakao_id.startswith("deleted:")
    assert await count(sessionmaker, StampCard, user_id=user_id) == 0
    assert await count(sessionmaker, Coupon, user_id=user_id) == 0
    assert (await ac.get("/api/auth/me")).status_code == 401
    # Kakao already unlinked the user: we must not call unlink again.
    assert kakao.requests == []


async def test_webhook_get_query_withdraws_user(ac, sessionmaker) -> None:
    user_id = await kakao_login(ac)
    res = await ac.get(
        WEBHOOK,
        params={"app_id": "123", "user_id": "4242", "referrer_type": "ACCOUNT_DELETE"},
        headers=auth(),
    )
    assert res.status_code == 200
    async with sessionmaker() as db:
        assert (await db.get(User, user_id)).deleted_at is not None


@pytest.mark.parametrize(
    "params",
    [
        {"user_id": "999999"},  # unknown user
        {"user_id": "4242"},  # already withdrawn (sent twice)
        {},  # missing user_id
        {"user_id": "deleted:abc"},
    ],
)
async def test_webhook_idempotent_200(ac, params) -> None:
    await kakao_login(ac)
    await ac.post(WEBHOOK, data={"user_id": "4242"}, headers=auth())
    res = await ac.post(WEBHOOK, data={"app_id": "1", **params}, headers=auth())
    assert res.status_code == 200


@pytest.mark.parametrize(
    "headers",
    [{}, auth("wrong"), {"Authorization": ADMIN_KEY}, {"Authorization": f"Bearer {ADMIN_KEY}"}],
)
async def test_webhook_rejects_bad_auth(ac, sessionmaker, headers) -> None:
    user_id = await kakao_login(ac)
    res = await ac.post(WEBHOOK, data={"user_id": "4242"}, headers=headers)
    assert res.status_code == 401
    assert ADMIN_KEY not in res.text
    async with sessionmaker() as db:
        assert (await db.get(User, user_id)).deleted_at is None


async def test_webhook_rejects_when_no_admin_key_configured(sessionmaker, kakao) -> None:
    app = build_app(sessionmaker, make_settings(kakao_admin_key=""), kakao)
    async with client_for(app) as c:
        res = await c.post(WEBHOOK, data={"user_id": "4242"}, headers={"Authorization": "KakaoAK "})
    assert res.status_code == 401


async def test_webhook_separate_primary_admin_key(sessionmaker, kakao) -> None:
    s = make_settings(kakao_admin_key=ADMIN_KEY, kakao_webhook_admin_key="primary-key")
    app = build_app(sessionmaker, s, kakao)
    async with client_for(app) as c:
        assert (await c.post(WEBHOOK, data={}, headers=auth())).status_code == 401
        assert (await c.post(WEBHOOK, data={}, headers=auth("primary-key"))).status_code == 200


async def test_webhook_app_id_mismatch_ignored(sessionmaker, kakao) -> None:
    app = build_app(
        sessionmaker, make_settings(kakao_admin_key=ADMIN_KEY, kakao_app_id="123"), kakao
    )
    async with client_for(app) as c:
        user_id = await kakao_login(c)
        res = await c.post(WEBHOOK, data={"app_id": "999", "user_id": "4242"}, headers=auth())
        assert res.status_code == 200
        async with sessionmaker() as db:
            assert (await db.get(User, user_id)).deleted_at is None
        res = await c.post(WEBHOOK, data={"app_id": "123", "user_id": "4242"}, headers=auth())
        async with sessionmaker() as db:
            assert (await db.get(User, user_id)).deleted_at is not None


async def test_webhook_logs_no_secrets(ac, caplog) -> None:
    caplog.set_level(logging.DEBUG)
    await kakao_login(ac)
    await ac.post(WEBHOOK, data={"user_id": "4242"}, headers=auth())
    await ac.post(WEBHOOK, data={"user_id": "4242"}, headers=auth("wrong-guess"))
    logs = " ".join(r.getMessage() for r in caplog.records if r.name.startswith("ssal_tamp"))
    assert ADMIN_KEY not in logs and "wrong-guess" not in logs
    assert "4242" not in logs.replace(kakao_ref("4242"), "")


async def test_webhook_csrf_exemption_is_exact_path(sessionmaker, kakao) -> None:
    app = build_app(sessionmaker, make_settings(kakao_admin_key=ADMIN_KEY), kakao)
    async with client_for(app) as c:
        res = await c.post(WEBHOOK + "x", data={}, headers=auth())
        assert res.status_code == 403
        res = await c.post(WEBHOOK, data={}, headers={**auth(), "Origin": "https://evil.example"})
        assert res.status_code == 200


async def test_dev_login_rejects_tombstone_ids(monkeypatch, sessionmaker, kakao) -> None:
    s = make_settings(app_env="dev", dev_login_enabled=True)

    def create():
        return _create_app(monkeypatch, APP_ENV="dev", DEV_LOGIN_ENABLED="true")

    app = build_app(sessionmaker, s, kakao, create=create)
    async with client_for(app) as c:
        res = await c.post(
            "/api/auth/dev/login", json={"kakao_id": "deleted:abc"}, headers=SAFE_HEADERS
        )
        assert res.status_code == 422
        ok = await c.post("/api/auth/dev/login", json={"kakao_id": "dev-1"}, headers=SAFE_HEADERS)
        assert ok.status_code == 200


# ------------------------------------------------------------------ LAN dev login


@pytest.mark.parametrize(
    ("url", "private"),
    [
        ("http://10.1.2.3:8080", True),
        ("http://172.16.0.1:8080", True),
        ("http://172.31.255.255", True),
        ("http://192.168.0.5:8080", True),
        ("http://[fd12:3456::1]:8080", True),
        ("http://172.32.0.1", False),
        ("http://8.8.8.8", False),
        ("http://[2001:4860::1]", False),
        ("http://[::ffff:192.168.0.5]", False),
        ("http://169.254.1.1", False),
        ("http://127.0.0.1:5173", False),
        ("http://my-pc.local:8080", False),
        ("http://192.168.0.5.nip.io", False),
        ("ftp://192.168.0.5", False),
    ],
)
def test_is_private_network_url(url, private) -> None:
    assert is_private_network_url(url) is private


@pytest.mark.parametrize(
    ("env", "allow", "base", "active"),
    [
        ("dev", False, "http://192.168.0.5:8080", False),
        ("dev", True, "http://192.168.0.5:8080", True),
        ("dev", True, "http://10.0.0.7:8080", True),
        ("dev", True, "http://[fd00::7]:8080", True),
        ("dev", True, "http://8.8.8.8:8080", False),
        ("dev", True, "http://my-pc.example:8080", False),
        ("test", True, "http://192.168.0.5:8080", False),
        ("dev", True, "http://localhost:5173", True),
    ],
)
def test_dev_login_lan_matrix(env, allow, base, active) -> None:
    s = make_settings(
        app_env=env,
        dev_login_enabled=True,
        dev_login_allow_private_network=allow,
        public_base_url=base,
    )
    assert s.dev_login_active is active


def test_dev_login_lan_never_in_prod() -> None:
    s = make_settings(
        app_env="prod",
        public_base_url="https://192.168.0.5",
        dev_login_enabled=True,
        dev_login_allow_private_network=True,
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
    ("env", "mounted", "lan"),
    [
        ({"PUBLIC_BASE_URL": "http://localhost:5173"}, True, False),
        (
            {
                "PUBLIC_BASE_URL": "http://192.168.0.5:8080",
                "DEV_LOGIN_ALLOW_PRIVATE_NETWORK": "true",
            },
            True,
            True,
        ),
        ({"PUBLIC_BASE_URL": "http://192.168.0.5:8080"}, False, False),
        (
            {"PUBLIC_BASE_URL": "http://8.8.8.8:8080", "DEV_LOGIN_ALLOW_PRIVATE_NETWORK": "true"},
            False,
            False,
        ),
    ],
)
async def test_dev_status_and_lan_warning(monkeypatch, caplog, env, mounted, lan) -> None:
    caplog.set_level(logging.WARNING, logger="ssal_tamp.main")
    app = _create_app(monkeypatch, APP_ENV="dev", DEV_LOGIN_ENABLED="true", **env)
    paths = app.openapi()["paths"]
    assert ("/api/auth/dev/status" in paths) is mounted
    assert ("/api/auth/dev/login" in paths) is mounted
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        res = await c.get("/api/auth/dev/status")
    if mounted:
        assert res.status_code == 200 and res.json() == {"dev_login": True}
    else:
        assert res.status_code == 404
    assert ("EXPOSED ON THE LAN" in caplog.text) is lan


async def test_dev_status_404_in_test_env(ac) -> None:
    res = await ac.get("/api/auth/dev/status")
    assert res.status_code == 404
