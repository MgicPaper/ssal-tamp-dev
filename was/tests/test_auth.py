from datetime import timedelta
from http.cookies import SimpleCookie
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi import Response
from sqlalchemy import select

from ssal_tamp.auth.next_url import safe_next
from ssal_tamp.auth.oauth_state import (
    SECURE_STATE_COOKIE_NAME as SECURE_STATE,
)
from ssal_tamp.auth.oauth_state import (
    STATE_COOKIE_NAME,
    state_cookie_name,
)
from ssal_tamp.auth.session_service import (
    SECURE_SESSION_COOKIE_NAME as SECURE_SESSION,
)
from ssal_tamp.auth.session_service import (
    SESSION_COOKIE_NAME,
    clear_session_cookie,
    session_cookie_name,
)
from ssal_tamp.core.security import generate_token, hash_token
from ssal_tamp.models import Session, User
from ssal_tamp.models.base import utcnow
from tests.auth_helpers import SAFE_HEADERS, FakeKakao, build_app, client_for, make_settings

# --------------------------------------------------------------------------- helpers


def set_cookies(res) -> dict[str, SimpleCookie]:
    """Parse every Set-Cookie header into {name: morsel}."""
    out = {}
    for raw in res.headers.get_list("set-cookie"):
        c = SimpleCookie()
        c.load(raw)
        for name, morsel in c.items():
            out[name] = (morsel, raw)
    return out


def assert_login_error(res, code: str) -> None:
    """Login errors 302 back to the SPA with only the code in the URL, and burn the state."""
    assert res.status_code == 302
    assert res.headers["location"] == f"http://localhost:5173/?login_error={code}"
    cookies = set_cookies(res)
    assert SESSION_COOKIE_NAME not in cookies
    assert cookies[STATE_COOKIE_NAME][0]["max-age"] == "0"


@pytest.fixture
def kakao() -> FakeKakao:
    return FakeKakao()


@pytest.fixture
def settings():
    return make_settings()


@pytest.fixture
async def ac(sessionmaker, settings, kakao):
    app = build_app(sessionmaker, settings, kakao)
    async with client_for(app) as c:
        yield c


async def start_login(ac, next_: str | None = "/c/tok123") -> tuple[str, str]:
    """Hit /kakao/login; return (state, state_cookie_value)."""
    params = {} if next_ is None else {"next": next_}
    res = await ac.get("/api/auth/kakao/login", params=params)
    assert res.status_code == 302
    state = parse_qs(urlsplit(res.headers["location"]).query)["state"][0]
    return state, res.cookies[STATE_COOKIE_NAME]


async def complete_login(ac, next_="/c/tok123"):
    state, _ = await start_login(ac, next_)
    return await ac.get("/api/auth/kakao/callback", params={"code": "abc", "state": state})


async def make_session(sessionmaker, *, expires_in: timedelta, revoked=False, deleted=False):
    token = generate_token()
    async with sessionmaker() as db:
        user = User(kakao_id=generate_token()[:20], nickname="n")
        if deleted:
            user.deleted_at = utcnow()
        db.add(user)
        await db.flush()
        db.add(
            Session(
                user_id=user.id,
                token_hash=hash_token(token),
                expires_at=utcnow() + expires_in,
                revoked_at=utcnow() if revoked else None,
            )
        )
        await db.commit()
        return token, user.id


# --------------------------------------------------------------------------- next validation


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, "/"),
        ("", "/"),
        ("/", "/"),
        ("/c/abc_DEF-123", "/c/abc_DEF-123"),
        ("/me?tab=coupons#top", "/me?tab=coupons#top"),
        ("/path%2F%2Fevil.com", "/path%2F%2Fevil.com"),  # encoded: stays a path
        ("//evil.com", "/"),
        ("///evil.com", "/"),
        ("/\\evil.com", "/"),
        ("\\\\evil.com", "/"),
        ("/foo\\bar", "/"),
        ("https://evil.com", "/"),
        ("http:/evil.com", "/"),
        ("javascript:alert(1)", "/"),
        ("evil.com", "/"),
        ("c/abc", "/"),
        ("/\t/evil.com", "/"),
        ("/\n/evil.com", "/"),
        ("/\r\nSet-Cookie:x=1", "/"),
        ("/\x00", "/"),
        ("/\x7f", "/"),
        ("/ space", "/"),
        ("/한글", "/"),
        ("/" + "a" * 511, "/" + "a" * 511),
        ("/" + "a" * 512, "/"),
    ],
)
def test_safe_next(value, expected) -> None:
    assert safe_next(value) == expected


@pytest.mark.parametrize("bad", ["//evil.com", "/\\evil.com", "https://evil.com"])
async def test_login_rejects_open_redirect_next(ac, bad) -> None:
    state, _ = await start_login(ac, bad)
    res = await ac.get("/api/auth/kakao/callback", params={"code": "c", "state": state})
    assert res.headers["location"] == "http://localhost:5173/"


# --------------------------------------------------------------------------- login redirect


async def test_login_redirects_to_kakao_with_state_cookie(ac, settings) -> None:
    res = await ac.get("/api/auth/kakao/login", params={"next": "/c/x"})
    assert res.status_code == 302
    loc = urlsplit(res.headers["location"])
    assert (loc.scheme, loc.netloc, loc.path) == ("https", "kauth.kakao.com", "/oauth/authorize")
    q = parse_qs(loc.query)
    assert q["client_id"] == ["rest-key"]
    assert q["redirect_uri"] == [settings.kakao_redirect_uri]
    assert q["response_type"] == ["code"]
    assert len(q["state"][0]) >= 40
    assert "client_secret" not in loc.query
    morsel, raw = set_cookies(res)[STATE_COOKIE_NAME]
    assert morsel["httponly"] and morsel["max-age"] == "600"
    assert morsel["samesite"].lower() == "lax"
    assert morsel["path"] == "/api/auth/kakao"
    assert not morsel["secure"]  # not prod
    # The cookie is signed, not plaintext state alone.
    assert q["state"][0] not in raw.split(";")[0].split("=", 1)[1].split(".")[1]


async def test_login_state_is_random(ac) -> None:
    s1, _ = await start_login(ac)
    s2, _ = await start_login(ac)
    assert s1 != s2


async def test_login_not_configured(sessionmaker, kakao) -> None:
    app = build_app(sessionmaker, make_settings(kakao_rest_api_key=""), kakao)
    async with client_for(app) as c:
        res = await c.get("/api/auth/kakao/login")
    assert_login_error(res, "KAKAO_NOT_CONFIGURED")


async def test_prod_cookie_flags_are_secure(sessionmaker, kakao) -> None:
    prod = make_settings(app_env="prod", public_base_url="https://stamp.example")
    app = build_app(sessionmaker, prod, kakao)
    async with client_for(app) as c:
        res = await c.get("/api/auth/kakao/login", params={"next": "/c/x"})
        cookies = set_cookies(res)
        assert STATE_COOKIE_NAME not in cookies
        morsel, raw = cookies[SECURE_STATE]
        # __Host- requires Secure, Path=/ and no Domain.
        assert morsel["secure"] and morsel["path"] == "/" and "domain" not in raw.lower()
        state = parse_qs(urlsplit(res.headers["location"]).query)["state"][0]
        c.cookies.set(SECURE_STATE, res.cookies[SECURE_STATE])
        res = await c.get("/api/auth/kakao/callback", params={"code": "a", "state": state})
    assert res.headers["location"] == "https://stamp.example/c/x"
    cookies = set_cookies(res)
    assert SESSION_COOKIE_NAME not in cookies
    morsel, raw = cookies[SECURE_SESSION]
    assert morsel["secure"] and morsel["httponly"] and morsel["path"] == "/"
    assert "domain" not in raw.lower()
    assert cookies[SECURE_STATE][0]["path"] == "/"


# --------------------------------------------------------------------------- callback: state


async def test_callback_state_missing_cookie(ac, kakao) -> None:
    state, _ = await start_login(ac)
    ac.cookies.clear()
    res = await ac.get("/api/auth/kakao/callback", params={"code": "c", "state": state})
    assert_login_error(res, "OAUTH_STATE_INVALID")
    assert kakao.requests == []


async def test_callback_state_missing_param(ac, kakao) -> None:
    await start_login(ac)
    res = await ac.get("/api/auth/kakao/callback", params={"code": "c"})
    assert_login_error(res, "OAUTH_STATE_INVALID")
    assert kakao.requests == []


async def test_callback_state_mismatch(ac, kakao) -> None:
    await start_login(ac)
    res = await ac.get("/api/auth/kakao/callback", params={"code": "c", "state": "attacker"})
    assert_login_error(res, "OAUTH_STATE_INVALID")
    assert kakao.requests == []


async def test_callback_state_tampered(ac, kakao) -> None:
    import base64
    import json

    state, cookie = await start_login(ac, "/c/ok")
    payload_b64, sig = cookie.split(".")
    payload = json.loads(base64.urlsafe_b64decode(payload_b64 + "=" * (-len(payload_b64) % 4)))
    payload["n"] = "//evil.com"
    forged = base64.urlsafe_b64encode(json.dumps(payload).encode()).rstrip(b"=").decode()
    ac.cookies.set(STATE_COOKIE_NAME, f"{forged}.{sig}")
    res = await ac.get("/api/auth/kakao/callback", params={"code": "c", "state": state})
    assert_login_error(res, "OAUTH_STATE_INVALID")
    assert kakao.requests == []

    for junk in ("garbage", "a.b", "..", f"{payload_b64}.{sig}x"):
        ac.cookies.set(STATE_COOKIE_NAME, junk)
        res = await ac.get("/api/auth/kakao/callback", params={"code": "c", "state": state})
        assert_login_error(res, "OAUTH_STATE_INVALID")


async def test_callback_state_signed_with_other_secret(sessionmaker, kakao) -> None:
    app_a = build_app(sessionmaker, make_settings(session_secret="a" * 48), kakao)
    app_b = build_app(sessionmaker, make_settings(session_secret="b" * 48), kakao)
    async with client_for(app_a) as a, client_for(app_b) as b:
        state, cookie = await start_login(a)
        b.cookies.set(STATE_COOKIE_NAME, cookie)
        res = await b.get("/api/auth/kakao/callback", params={"code": "c", "state": state})
    assert_login_error(res, "OAUTH_STATE_INVALID")


async def test_callback_state_expired(ac, kakao, monkeypatch) -> None:
    from ssal_tamp.auth import oauth_state

    state, _ = await start_login(ac)
    real = oauth_state.utcnow
    monkeypatch.setattr(oauth_state, "utcnow", lambda: real() + timedelta(minutes=11))
    res = await ac.get("/api/auth/kakao/callback", params={"code": "c", "state": state})
    assert_login_error(res, "OAUTH_STATE_INVALID")
    assert kakao.requests == []


# --------------------------------------------------------------------------- callback: Kakao


async def test_callback_kakao_error_redirects_without_login(ac, kakao, sessionmaker) -> None:
    state, _ = await start_login(ac, "/c/tok")
    res = await ac.get(
        "/api/auth/kakao/callback",
        params={"error": "access_denied", "error_description": "User denied", "state": state},
    )
    assert res.status_code == 302
    assert res.headers["location"] == "http://localhost:5173/c/tok"
    cookies = set_cookies(res)
    assert SESSION_COOKIE_NAME not in cookies
    assert cookies[STATE_COOKIE_NAME][0]["max-age"] == "0"
    assert kakao.requests == []
    async with sessionmaker() as db:
        assert (await db.scalars(select(User))).all() == []


async def test_callback_kakao_error_still_requires_state(ac) -> None:
    res = await ac.get("/api/auth/kakao/callback", params={"error": "access_denied"})
    assert_login_error(res, "OAUTH_STATE_INVALID")


async def test_callback_creates_new_user_and_session(ac, kakao, sessionmaker, settings) -> None:
    res = await complete_login(ac, "/c/tok123")
    assert res.status_code == 302
    assert res.headers["location"] == "http://localhost:5173/c/tok123"

    # Token exchange: form POST with client_secret.
    token_req = kakao.requests[0]
    assert token_req.method == "POST"
    form = parse_qs(token_req.content.decode())
    assert form == {
        "grant_type": ["authorization_code"],
        "client_id": ["rest-key"],
        "redirect_uri": [settings.kakao_redirect_uri],
        "code": ["abc"],
        "client_secret": ["client-secret"],
    }

    cookies = set_cookies(res)
    morsel, _ = cookies[SESSION_COOKIE_NAME]
    assert morsel["httponly"]
    assert morsel["samesite"].lower() == "lax"
    assert morsel["path"] == "/"
    assert morsel["max-age"] == str(60 * 86400)
    assert not morsel["secure"]
    assert cookies[STATE_COOKIE_NAME][0]["max-age"] == "0"
    # Kakao tokens never reach the browser.
    assert "kakao-access-xyz" not in res.text and "kakao-access-xyz" not in str(res.headers)

    token = morsel.value
    async with sessionmaker() as db:
        user = await db.scalar(select(User))
        assert (user.kakao_id, user.nickname, user.deleted_at) == ("4242", "Kim", None)
        sess = await db.scalar(select(Session))
        assert sess.token_hash == hash_token(token) and sess.token_hash != token
        assert sess.user_id == user.id
        remaining = sess.expires_at - utcnow()
        assert timedelta(days=59) < remaining <= timedelta(days=60)

    me = await ac.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json() == {"id": user.id, "nickname": "Kim"}


async def test_callback_existing_user_updates_nickname(ac, kakao, sessionmaker) -> None:
    await complete_login(ac)
    kakao.nickname = "Lee"
    await complete_login(ac)
    async with sessionmaker() as db:
        users = (await db.scalars(select(User))).all()
        assert [(u.kakao_id, u.nickname) for u in users] == [("4242", "Lee")]
        sessions = (await db.scalars(select(Session).order_by(Session.id))).all()
    # Each login is a NEW session; the browser's previous one is revoked.
    assert len(sessions) == 2
    assert sessions[0].revoked_at is not None and sessions[1].revoked_at is None


async def test_callback_missing_nickname_keeps_existing(ac, kakao, sessionmaker) -> None:
    await complete_login(ac)
    kakao.nickname = None
    await complete_login(ac)
    async with sessionmaker() as db:
        assert (await db.scalar(select(User))).nickname == "Kim"


async def test_callback_never_reactivates_legacy_deleted_user(ac, kakao, sessionmaker) -> None:
    # A row soft-deleted before tombstoning existed still holds the real kakao_id: login
    # scrubs it and creates a NEW user (I2 option B), never reactivating the old one.
    async with sessionmaker() as db:
        old = User(kakao_id="4242", nickname="old", deleted_at=utcnow())
        db.add(old)
        await db.commit()
        old_id = old.id
    res = await complete_login(ac)
    assert res.status_code == 302
    async with sessionmaker() as db:
        users = {u.id: u for u in (await db.scalars(select(User))).all()}
    assert len(users) == 2
    assert users[old_id].deleted_at is not None
    assert users[old_id].kakao_id.startswith("deleted:") and users[old_id].nickname is None
    me = await ac.get("/api/auth/me")
    assert me.status_code == 200 and me.json()["id"] != old_id


async def test_session_fixation_preplanted_cookie_not_reused(ac, sessionmaker) -> None:
    planted, _ = await make_session(sessionmaker, expires_in=timedelta(days=30))
    ac.cookies.set(SESSION_COOKIE_NAME, planted)
    res = await complete_login(ac)
    new = set_cookies(res)[SESSION_COOKIE_NAME][0].value
    assert new != planted
    async with sessionmaker() as db:
        old = await db.scalar(select(Session).where(Session.token_hash == hash_token(planted)))
    assert old.revoked_at is not None


@pytest.mark.parametrize(
    "setup",
    [
        {"token_status": 400},
        {"token_status": 500},
        {"me_status": 401},
        {"raise_network": True},
        {"kakao_id": None},
    ],
)
async def test_callback_kakao_failures(ac, kakao, sessionmaker, setup) -> None:
    for k, v in setup.items():
        setattr(kakao, k, v)
    res = await complete_login(ac)
    assert_login_error(res, "KAKAO_LOGIN_FAILED")
    assert "kakao-access-xyz" not in res.text
    async with sessionmaker() as db:
        assert (await db.scalars(select(Session))).all() == []


async def test_callback_without_code(ac) -> None:
    state, _ = await start_login(ac)
    res = await ac.get("/api/auth/kakao/callback", params={"state": state})
    assert_login_error(res, "KAKAO_LOGIN_FAILED")


# --------------------------------------------------------------------------- sessions


async def test_me_without_cookie_is_401(ac) -> None:
    res = await ac.get("/api/auth/me")
    assert res.status_code == 401
    assert res.json()["error"]["code"] == "UNAUTHORIZED"


async def test_me_with_unknown_token_is_401(ac) -> None:
    ac.cookies.set(SESSION_COOKIE_NAME, generate_token())
    assert (await ac.get("/api/auth/me")).status_code == 401


@pytest.mark.parametrize(
    "kwargs",
    [
        {"expires_in": timedelta(seconds=-1)},
        {"expires_in": timedelta(days=30), "revoked": True},
        {"expires_in": timedelta(days=30), "deleted": True},
    ],
    ids=["expired", "revoked", "deleted-user"],
)
async def test_invalid_sessions_are_401(ac, sessionmaker, kwargs) -> None:
    token, _ = await make_session(sessionmaker, **kwargs)
    ac.cookies.set(SESSION_COOKIE_NAME, token)
    assert (await ac.get("/api/auth/me")).status_code == 401


async def test_fresh_session_not_refreshed(ac, sessionmaker) -> None:
    token, _ = await make_session(sessionmaker, expires_in=timedelta(days=45))
    ac.cookies.set(SESSION_COOKIE_NAME, token)
    res = await ac.get("/api/auth/me")
    assert res.status_code == 200
    assert SESSION_COOKIE_NAME not in set_cookies(res)
    async with sessionmaker() as db:
        sess = await db.scalar(select(Session))
    assert sess.expires_at - utcnow() < timedelta(days=46)


async def test_sliding_refresh_when_less_than_half_ttl_left(ac, sessionmaker) -> None:
    token, _ = await make_session(sessionmaker, expires_in=timedelta(days=10))
    ac.cookies.set(SESSION_COOKIE_NAME, token)
    res = await ac.get("/api/auth/me")
    assert res.status_code == 200
    morsel, _ = set_cookies(res)[SESSION_COOKIE_NAME]
    assert morsel.value == token
    assert morsel["max-age"] == str(60 * 86400)
    assert morsel["httponly"] and morsel["path"] == "/"
    async with sessionmaker() as db:
        sess = await db.scalar(select(Session))
    assert sess.expires_at - utcnow() > timedelta(days=59)


# --------------------------------------------------------------------------- logout


async def test_logout_revokes_and_clears(ac, sessionmaker) -> None:
    await complete_login(ac)
    assert (await ac.get("/api/auth/me")).status_code == 200
    token = ac.cookies[SESSION_COOKIE_NAME]
    res = await ac.post("/api/auth/logout", headers=SAFE_HEADERS)
    assert res.status_code == 204
    assert res.content == b""
    morsel, _ = set_cookies(res)[SESSION_COOKIE_NAME]
    assert morsel["max-age"] == "0" and morsel["path"] == "/"
    async with sessionmaker() as db:
        assert (await db.scalar(select(Session))).revoked_at is not None
    # Even if the browser kept the cookie, it no longer works.
    ac.cookies.set(SESSION_COOKIE_NAME, token)
    assert (await ac.get("/api/auth/me")).status_code == 401


async def test_logout_is_idempotent(ac) -> None:
    res = await ac.post("/api/auth/logout", headers=SAFE_HEADERS)
    assert res.status_code == 204
    ac.cookies.set(SESSION_COOKIE_NAME, "not-a-real-token")
    for _ in range(2):
        assert (await ac.post("/api/auth/logout", headers=SAFE_HEADERS)).status_code == 204


# --------------------------------------------------------------------------- dev login


def _app_factory(monkeypatch, **env):
    from ssal_tamp.core.config import get_settings
    from ssal_tamp.main import create_app

    def create():
        for k, v in env.items():
            monkeypatch.setenv(k, v)
        get_settings.cache_clear()
        try:
            return create_app()
        finally:
            get_settings.cache_clear()

    return create


@pytest.mark.parametrize(
    ("env", "enabled"),
    [
        ({"APP_ENV": "dev", "DEV_LOGIN_ENABLED": "true"}, True),
        ({"APP_ENV": "dev", "DEV_LOGIN_ENABLED": "false"}, False),
        ({"APP_ENV": "test", "DEV_LOGIN_ENABLED": "true"}, False),
    ],
)
async def test_dev_login_gating(monkeypatch, sessionmaker, kakao, env, enabled) -> None:
    settings = make_settings(
        app_env=env["APP_ENV"], dev_login_enabled=env["DEV_LOGIN_ENABLED"] == "true"
    )
    app = build_app(sessionmaker, settings, kakao, create=_app_factory(monkeypatch, **env))
    assert ("/api/auth/dev/login" in app.openapi()["paths"]) is enabled
    async with client_for(app) as c:
        res = await c.post(
            "/api/auth/dev/login",
            json={"kakao_id": "dev-1", "nickname": "Dev"},
            headers=SAFE_HEADERS,
        )
        if not enabled:
            assert res.status_code == 404
            assert res.json()["error"]["code"] == "NOT_FOUND"
            return
        assert res.status_code == 200
        assert res.json()["nickname"] == "Dev"
        morsel, _ = set_cookies(res)[SESSION_COOKIE_NAME]
        assert morsel["httponly"]
        me = await c.get("/api/auth/me")
        assert me.json() == res.json()


def test_dev_login_never_in_prod() -> None:
    s = make_settings(
        app_env="prod", dev_login_enabled=True, public_base_url="https://stamp.example"
    )
    assert not s.dev_login_active


async def test_callback_oversized_params_redirect_not_422(ac, kakao) -> None:
    state, _ = await start_login(ac)
    res = await ac.get("/api/auth/kakao/callback", params={"code": "c", "state": "x" * 300})
    assert_login_error(res, "OAUTH_STATE_INVALID")
    state, _ = await start_login(ac)
    res = await ac.get("/api/auth/kakao/callback", params={"code": "c" * 2000, "state": state})
    assert_login_error(res, "KAKAO_LOGIN_FAILED")
    assert kakao.requests == []


async def test_login_error_url_carries_no_other_data(ac, kakao) -> None:
    kakao.token_status = 400
    state, _ = await start_login(ac, "/c/secret-token")
    res = await ac.get(
        "/api/auth/kakao/callback",
        params={"code": "the-code", "state": state, "error_description": "x"},
    )
    loc = urlsplit(res.headers["location"])
    assert parse_qs(loc.query) == {"login_error": ["KAKAO_LOGIN_FAILED"]}
    assert (loc.path, loc.fragment) == ("/", "")
    assert "secret-token" not in res.headers["location"]
    assert "the-code" not in res.headers["location"]


@pytest.mark.parametrize(
    ("app_env", "base", "secure"),
    [
        ("test", "http://localhost:5173", False),
        ("dev", "http://localhost:5173", False),
        ("test", "https://staging.example", True),
        ("dev", "HTTPS://staging.example", True),
        ("prod", "https://stamp.example", True),
    ],
)
async def test_secure_flag_follows_https_or_prod(sessionmaker, kakao, app_env, base, secure):
    s = make_settings(app_env=app_env, public_base_url=base)
    assert s.secure_cookies is secure
    app = build_app(sessionmaker, s, kakao)
    state_name = SECURE_STATE if secure else STATE_COOKIE_NAME
    session_name = SECURE_SESSION if secure else SESSION_COOKIE_NAME
    assert state_cookie_name(s) == state_name and session_cookie_name(s) == session_name
    async with client_for(app) as c:
        res = await c.get("/api/auth/kakao/login")
        morsel = set_cookies(res)[state_name][0]
        assert bool(morsel["secure"]) is secure
        assert morsel["path"] == ("/" if secure else "/api/auth/kakao")
        state = parse_qs(urlsplit(res.headers["location"]).query)["state"][0]
        c.cookies.set(state_name, res.cookies[state_name])
        res = await c.get("/api/auth/kakao/callback", params={"code": "a", "state": state})
        cookies = set_cookies(res)
        assert bool(cookies[session_name][0]["secure"]) is secure
        assert bool(cookies[state_name][0]["secure"]) is secure
    # Logout's clearing cookie carries the same name and flag.
    cleared = Response()
    clear_session_cookie(cleared, s)
    assert cleared.headers["set-cookie"].startswith(f"{session_name}=")
    assert ("secure" in cleared.headers["set-cookie"].lower()) is secure
