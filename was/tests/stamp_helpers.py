"""Shared helpers (not fixtures) for the store / stamp / public API tests."""

from collections.abc import AsyncIterator
from dataclasses import dataclass, field

from fastapi import FastAPI, Request
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ssal_tamp.auth.deps import get_current_user
from ssal_tamp.core.config import get_settings
from ssal_tamp.core.db import get_session
from ssal_tamp.core.security import generate_token, hash_token
from ssal_tamp.models import Store, StoreKey, User


@dataclass
class Ctx:
    """Mutable per-test state: `user` is what get_current_user returns (None -> 401)."""

    client: AsyncClient
    sessionmaker: async_sessionmaker[AsyncSession]
    user: User | None = None
    users: dict[str, User] = field(default_factory=dict)

    async def make_store(self, **kw) -> tuple[Store, str]:
        key = "sk_live_" + generate_token()
        async with self.sessionmaker() as s, s.begin():
            store = Store(name=kw.pop("name", "카페"), **kw)
            s.add(store)
            await s.flush()
            s.add(StoreKey(store_id=store.id, key_hash=hash_token(key)))
        return store, key

    async def make_user(self) -> User:
        async with self.sessionmaker() as s, s.begin():
            user = User(kakao_id=f"k{len(self.users)}-{generate_token()[:8]}", nickname="n")
            s.add(user)
        self.users[user.id] = user
        return user

    async def issue(self, key: str) -> dict:
        res = await self.client.post(
            "/api/store/qr-tokens?state=auto",
            json={"type": "accumulate", "count": 1},
            headers={"X-Store-Key": key},
        )
        assert res.status_code == 201, res.text
        return res.json()

    async def claim(self, token: str, as_user: User | None = None):
        # `as_user` lets concurrent requests act as different users (see the override).
        headers = {TEST_USER_HEADER: as_user.id} if as_user else {}
        return await self.client.post("/api/stamps/claim", json={"token": token}, headers=headers)


TEST_USER_HEADER = "X-Test-User"


def browser_origin() -> str:
    """Origin of the SPA (PUBLIC_BASE_URL), as a real browser would send it."""
    from ssal_tamp.core.config import normalize_origin

    origin = normalize_origin(get_settings().public_base_url)
    assert origin is not None
    return origin


def token_of(issued: dict) -> str:
    return issued["url"].rsplit("/c/", 1)[1]


async def make_ctx(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession]
) -> AsyncIterator[Ctx]:
    async def _session() -> AsyncIterator[AsyncSession]:
        async with sessionmaker() as s:
            yield s

    # Like a browser on the SPA: every request carries the trusted Origin (CSRF check).
    headers = {"Origin": browser_origin()}
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test", headers=headers
    ) as c:
        ctx = Ctx(client=c, sessionmaker=sessionmaker)

        def _user(request: Request) -> User:
            from ssal_tamp.core.errors import AppError

            user = ctx.users.get(request.headers.get(TEST_USER_HEADER, ""), ctx.user)
            if user is None:
                raise AppError.unauthorized()
            return user

        app.dependency_overrides[get_session] = _session
        app.dependency_overrides[get_current_user] = _user
        try:
            yield ctx
        finally:
            app.dependency_overrides.clear()
