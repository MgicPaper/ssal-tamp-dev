from httpx import AsyncClient


async def test_health(client: AsyncClient) -> None:
    res = await client.get("/api/health")
    assert res.status_code == 200
    assert res.json() == {"status": "ok"}


async def test_security_headers(client: AsyncClient) -> None:
    res = await client.get("/api/health")
    assert res.headers["x-content-type-options"] == "nosniff"
    assert res.headers["referrer-policy"] == "no-referrer"
    assert res.headers["x-frame-options"] == "DENY"
    assert res.headers["cache-control"] == "no-store"


async def test_routers_mounted_but_empty(client: AsyncClient) -> None:
    from ssal_tamp.auth.router import router as auth_router
    from ssal_tamp.customer.router import me_router, stamps_router
    from ssal_tamp.public.router import router as public_router
    from ssal_tamp.store.router import router as store_router

    prefixes = {
        r.prefix for r in (auth_router, store_router, stamps_router, me_router, public_router)
    }
    assert prefixes == {"/api/auth", "/api/store", "/api/stamps", "/api/me", "/api/public"}
    # Endpoint logic belongs to other tasks; unknown paths use the error format.
    res = await client.get("/api/me/stamp-cards")
    assert res.status_code == 404
    assert res.json()["error"]["code"] == "NOT_FOUND"
