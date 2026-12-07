import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ssal_tamp.core.config import normalize_origin
from ssal_tamp.core.csrf import CsrfOriginMiddleware
from ssal_tamp.core.errors import register_error_handlers
from tests.auth_helpers import FakeKakao, build_app, client_for, make_settings

TRUSTED = "https://stamp.example"


def _app() -> FastAPI:
    app = FastAPI()
    register_error_handlers(app)
    app.add_middleware(CsrfOriginMiddleware, trusted_origins={TRUSTED})

    @app.api_route(
        "/api/thing", methods=["GET", "HEAD", "OPTIONS", "POST", "PUT", "PATCH", "DELETE"]
    )
    async def thing() -> dict:
        return {"ok": True}

    @app.post("/api/store/qr-tokens")
    async def store() -> dict:
        return {"ok": True}

    @app.post("/api/storefront")
    async def storefront() -> dict:
        return {"ok": True}

    @app.post("/not-api")
    async def not_api() -> dict:
        return {"ok": True}

    return app


@pytest.fixture
async def c():
    async with AsyncClient(transport=ASGITransport(app=_app()), base_url=TRUSTED) as client:
        yield client


def _rejected(res) -> bool:
    return res.status_code == 403 and res.json() == {
        "error": {"code": "CSRF_REJECTED", "message": "Cross-site request rejected"}
    }


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
async def test_unsafe_without_origin_rejected(c, method) -> None:
    assert _rejected(await c.request(method, "/api/thing"))


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
async def test_unsafe_with_trusted_origin_ok(c, method) -> None:
    res = await c.request(method, "/api/thing", headers={"Origin": TRUSTED})
    assert res.status_code == 200


@pytest.mark.parametrize("method", ["GET", "HEAD", "OPTIONS"])
async def test_safe_methods_not_checked(c, method) -> None:
    res = await c.request(method, "/api/thing", headers={"Origin": "https://evil.example"})
    assert res.status_code == 200


@pytest.mark.parametrize(
    "origin",
    [
        "https://evil.example",
        "http://stamp.example",  # scheme downgrade
        "https://stamp.example:8443",
        "https://stamp.example.evil.com",
        "https://evilstamp.example",
        "null",
        "",
        "stamp.example",
    ],
)
async def test_untrusted_origins_rejected(c, origin) -> None:
    assert _rejected(await c.post("/api/thing", headers={"Origin": origin}))


@pytest.mark.parametrize("origin", ["https://STAMP.example", "https://stamp.example:443"])
async def test_origin_normalized(c, origin) -> None:
    assert (await c.post("/api/thing", headers={"Origin": origin})).status_code == 200


async def test_referer_fallback(c) -> None:
    ok = await c.post("/api/thing", headers={"Referer": f"{TRUSTED}/c/abc?x=1"})
    assert ok.status_code == 200
    assert _rejected(await c.post("/api/thing", headers={"Referer": "https://evil.example/"}))


async def test_bad_origin_not_rescued_by_referer(c) -> None:
    res = await c.post("/api/thing", headers={"Origin": "null", "Referer": f"{TRUSTED}/"})
    assert _rejected(res)


async def test_store_api_with_store_key_exempt(c) -> None:
    key = {"X-Store-Key": "sk_anything"}
    res = await c.post("/api/store/qr-tokens", headers={**key, "Origin": "https://evil.example"})
    assert res.status_code == 200
    assert (await c.post("/api/store/qr-tokens", headers=key)).status_code == 200


async def test_store_api_without_store_key_is_checked(c) -> None:
    # A future cookie-authenticated store route must not be silently exempt.
    assert _rejected(await c.post("/api/store/qr-tokens"))
    res = await c.post("/api/store/qr-tokens", headers={"Origin": "https://evil.example"})
    assert _rejected(res)
    res = await c.post("/api/store/qr-tokens", headers={"Origin": TRUSTED})
    assert res.status_code == 200


async def test_store_key_header_does_not_exempt_other_paths(c) -> None:
    res = await c.post("/api/thing", headers={"X-Store-Key": "sk_anything"})
    assert _rejected(res)


async def test_store_prefix_match_is_exact(c) -> None:
    assert _rejected(await c.post("/api/storefront"))


async def test_non_api_paths_not_checked(c) -> None:
    assert (await c.post("/not-api")).status_code == 200


# ----------------------------------------------------------------- real app wiring / settings


async def test_real_app_rejects_cross_site_logout(sessionmaker) -> None:
    app = build_app(sessionmaker, make_settings(), FakeKakao())
    async with client_for(app) as client:
        res = await client.post("/api/auth/logout", headers={"Origin": "https://evil.example"})
        assert _rejected(res)
        # Security headers still wrap the CSRF response.
        assert res.headers["x-content-type-options"] == "nosniff"
        res = await client.post("/api/auth/logout", headers={"Origin": "http://localhost:5173"})
        assert res.status_code == 204
        # /api/store/ with X-Store-Key is exempt: no CSRF 403 even without Origin
        # (the bogus key then fails store auth instead).
        res = await client.post("/api/store/qr-tokens", json={}, headers={"X-Store-Key": "x"})
        assert res.status_code == 401
        assert res.json()["error"]["code"] == "STORE_KEY_INVALID"
        # Without the header it is CSRF-checked like any other route.
        assert _rejected(await client.post("/api/store/qr-tokens", json={}))


def test_trusted_origins_from_settings() -> None:
    s = make_settings(public_base_url="http://localhost:5173/")
    assert s.csrf_trusted_origins == {"http://localhost:5173"}

    dev = make_settings(app_env="dev", public_base_url="http://192.168.0.5:5173")
    assert dev.csrf_trusted_origins == {
        "http://192.168.0.5:5173",
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    }

    extra = make_settings(allowed_origins=" https://a.example , https://b.example:8443 ,")
    assert extra.csrf_trusted_origins == {
        "http://localhost:5173",
        "https://a.example",
        "https://b.example:8443",
    }

    prod = make_settings(app_env="prod", public_base_url="https://stamp.example")
    assert prod.csrf_trusted_origins == {"https://stamp.example"}


def test_prod_rejects_http_allowed_origins() -> None:
    with pytest.raises(ValueError, match="ALLOWED_ORIGINS"):
        make_settings(
            app_env="prod",
            public_base_url="https://stamp.example",
            allowed_origins="http://localhost:5173",
        )


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://Stamp.Example/path?q", "https://stamp.example"),
        ("http://localhost:80", "http://localhost"),
        ("http://[::1]:5173", "http://[::1]:5173"),
        ("ftp://x.example", None),
        ("null", None),
        ("http://x:notaport", None),
        ("//x.example", None),
    ],
)
def test_normalize_origin(url, expected) -> None:
    assert normalize_origin(url) == expected
