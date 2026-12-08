"""Store-key auth, QR issuance/status, claim, /api/me and /api/public endpoints."""

import asyncio
from collections.abc import AsyncIterator
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import event, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from ssal_tamp.core.config import get_settings
from ssal_tamp.core.db import make_sessionmaker
from ssal_tamp.core.security import hash_token
from ssal_tamp.main import app
from ssal_tamp.models import Base, Coupon, QrToken, StampCard, StampLog, StoreKey
from ssal_tamp.models.base import utcnow
from ssal_tamp.services import qr_tokens
from tests.stamp_helpers import Ctx, make_ctx, token_of


@pytest.fixture
async def ctx(sessionmaker: async_sessionmaker[AsyncSession]) -> AsyncIterator[Ctx]:
    async for c in make_ctx(app, sessionmaker):
        yield c


def err(res) -> str:
    return res.json()["error"]["code"]


# --- store key ------------------------------------------------------------------------


async def test_store_key_missing_wrong_revoked_are_identical(ctx: Ctx) -> None:
    store, key = await ctx.make_store()
    body = {"type": "accumulate", "count": 1}
    async with ctx.sessionmaker() as s, s.begin():
        await s.execute(
            update(StoreKey).where(StoreKey.store_id == store.id).values(revoked_at=utcnow())
        )
    responses = [
        await ctx.client.post("/api/store/qr-tokens?state=auto", json=body),
        await ctx.client.post(
            "/api/store/qr-tokens?state=auto", json=body, headers={"X-Store-Key": "nope"}
        ),
        await ctx.client.post(
            "/api/store/qr-tokens?state=auto", json=body, headers={"X-Store-Key": key}
        ),
    ]
    for res in responses:
        assert res.status_code == 401
        assert res.json() == responses[0].json()
        assert err(res) == "STORE_KEY_INVALID"
    res = await ctx.client.get("/api/store/qr-tokens/x", headers={"X-Store-Key": key})
    assert res.status_code == 401


# --- issuance ---------------------------------------------------------------------------


async def test_issue_token_stores_only_hash(ctx: Ctx) -> None:
    _, key = await ctx.make_store()
    data = await ctx.issue(key)
    settings = get_settings()
    assert set(data) == {"id", "url", "expires_at", "ttl_seconds", "state"}
    assert data["ttl_seconds"] == settings.qr_token_ttl_seconds
    assert data["url"].startswith(f"{settings.public_base_url}/c/")
    token = token_of(data)
    async with ctx.sessionmaker() as s:
        row = await s.get(QrToken, data["id"])
    assert row is not None
    assert row.token_hash == hash_token(token)
    assert token not in (row.token_hash, row.id)
    ttl = (row.expires_at - row.created_at).total_seconds()
    assert ttl == settings.qr_token_ttl_seconds


@pytest.mark.parametrize("count", [0, 2, 10, -1])
async def test_issue_count_other_than_one_rejected(ctx: Ctx, count: int) -> None:
    _, key = await ctx.make_store()
    res = await ctx.client.post(
        "/api/store/qr-tokens?state=auto",
        json={"type": "accumulate", "count": count},
        headers={"X-Store-Key": key},
    )
    assert res.status_code == 422
    assert err(res) == "VALIDATION_ERROR"


async def test_issue_cap_per_store(ctx: Ctx, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "qr_issue_limit_per_hour", 2)
    _, key = await ctx.make_store()
    _, other_key = await ctx.make_store(name="other")
    await ctx.issue(key)
    await ctx.issue(key)
    res = await ctx.client.post(
        "/api/store/qr-tokens?state=auto", json={"count": 1}, headers={"X-Store-Key": key}
    )
    assert res.status_code == 429
    assert err(res) == "RATE_LIMITED"
    assert 1 <= int(res.headers["retry-after"]) <= 3600
    await ctx.issue(other_key)  # the cap is per store


async def test_issue_cap_window_is_one_hour(ctx: Ctx, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "qr_issue_limit_per_hour", 1)
    _, key = await ctx.make_store()
    first = await ctx.issue(key)
    async with ctx.sessionmaker() as s, s.begin():
        await s.execute(
            update(QrToken)
            .where(QrToken.id == first["id"])
            .values(created_at=utcnow() - timedelta(hours=1, seconds=1))
        )
    await ctx.issue(key)


# --- status -----------------------------------------------------------------------------


async def test_status_lifecycle_and_store_scoping(ctx: Ctx) -> None:
    _, key = await ctx.make_store()
    _, other_key = await ctx.make_store(name="other")
    data = await ctx.issue(key)
    url = f"/api/store/qr-tokens/{data['id']}"

    res = await ctx.client.get(url, headers={"X-Store-Key": key})
    assert res.json() == {"id": data["id"], "status": "issued", "claimed_at": None}

    # Another store's key sees the same 404 as a nonexistent id.
    other = await ctx.client.get(url, headers={"X-Store-Key": other_key})
    missing = await ctx.client.get("/api/store/qr-tokens/nope", headers={"X-Store-Key": key})
    assert other.status_code == missing.status_code == 404
    assert other.json() == missing.json()
    assert err(other) == "TOKEN_INVALID"

    ctx.user = await ctx.make_user()
    assert (await ctx.claim(token_of(data))).status_code == 200
    res = await ctx.client.get(url, headers={"X-Store-Key": key})
    assert res.json()["status"] == "claimed"
    assert res.json()["claimed_at"] is not None

    expired = await ctx.issue(key)
    await _expire(ctx, expired["id"])
    res = await ctx.client.get(
        f"/api/store/qr-tokens/{expired['id']}", headers={"X-Store-Key": key}
    )
    assert res.json()["status"] == "expired"


async def _expire(ctx: Ctx, token_id: str) -> None:
    async with ctx.sessionmaker() as s, s.begin():
        await s.execute(
            update(QrToken)
            .where(QrToken.id == token_id)
            .values(expires_at=utcnow() - timedelta(seconds=1))
        )


# --- claim ------------------------------------------------------------------------------


async def test_claim_requires_login(ctx: Ctx) -> None:
    _, key = await ctx.make_store()
    data = await ctx.issue(key)
    res = await ctx.claim(token_of(data))
    assert res.status_code == 401
    assert err(res) == "UNAUTHORIZED"


async def test_claim_happy_path(ctx: Ctx) -> None:
    store, key = await ctx.make_store(stamp_goal=10)
    ctx.user = await ctx.make_user()
    data = await ctx.issue(key)
    res = await ctx.claim(token_of(data))
    assert res.status_code == 200
    assert res.json() == {
        "store": {"public_id": store.public_id, "name": store.name},
        "count": 1,
        "goal": 10,
        "coupon_issued": False,
    }
    async with ctx.sessionmaker() as s:
        tok = await s.get(QrToken, data["id"])
        assert tok is not None and tok.used_by == ctx.user.id and tok.used_at is not None
        logs = (await s.scalars(select(StampLog))).all()
        assert [(lg.user_id, lg.qr_token_id, lg.delta) for lg in logs] == [
            (ctx.user.id, data["id"], 1)
        ]


async def test_claim_nonexistent_and_malformed(ctx: Ctx) -> None:
    ctx.user = await ctx.make_user()
    res = await ctx.claim("A" * 43)
    assert res.status_code == 404
    assert err(res) == "TOKEN_INVALID"
    res = await ctx.claim("bad token!")
    assert res.status_code == 422


async def test_claim_expired(ctx: Ctx) -> None:
    _, key = await ctx.make_store()
    ctx.user = await ctx.make_user()
    data = await ctx.issue(key)
    await _expire(ctx, data["id"])
    res = await ctx.claim(token_of(data))
    assert res.status_code == 410
    assert err(res) == "TOKEN_EXPIRED"
    async with ctx.sessionmaker() as s:
        assert (await s.get(QrToken, data["id"])).used_at is None  # type: ignore[union-attr]
        assert await s.scalar(select(func.count()).select_from(StampCard)) == 0


async def test_claim_used_by_someone_else(ctx: Ctx) -> None:
    _, key = await ctx.make_store()
    data = await ctx.issue(key)
    ctx.user = await ctx.make_user()
    assert (await ctx.claim(token_of(data))).status_code == 200
    ctx.user = await ctx.make_user()
    res = await ctx.claim(token_of(data))
    assert res.status_code == 409
    assert err(res) == "TOKEN_USED"


async def test_claim_retry_by_same_user_is_idempotent(ctx: Ctx) -> None:
    store, key = await ctx.make_store(stamp_goal=2, cooldown_sec=600)
    ctx.user = await ctx.make_user()
    first = await ctx.claim(token_of(await ctx.issue(key)))
    assert first.json()["count"] == 1
    # Goal-reaching claim; then retry it (lost response): no second stamp, no coupon.
    data = await ctx.issue(key)
    async with ctx.sessionmaker() as s, s.begin():  # skip the cooldown for the 2nd stamp
        await s.execute(update(StampCard).values(last_stamped_at=None))
    second = await ctx.claim(token_of(data))
    assert second.json() == {
        "store": {"public_id": store.public_id, "name": store.name},
        "count": 0,
        "goal": 2,
        "coupon_issued": True,
    }
    retry = await ctx.claim(token_of(data))  # within cooldown: still 200, not COOLDOWN
    assert retry.status_code == 200
    assert retry.json() == {**second.json(), "coupon_issued": False}
    # Even after the token expires, its owner's retry stays idempotent.
    await _expire(ctx, data["id"])
    assert (await ctx.claim(token_of(data))).status_code == 200
    async with ctx.sessionmaker() as s:
        assert await s.scalar(select(func.count()).select_from(StampLog)) == 2
        assert await s.scalar(select(func.count()).select_from(Coupon)) == 1


async def test_cooldown_does_not_consume_token(ctx: Ctx) -> None:
    _, key = await ctx.make_store(cooldown_sec=600)
    ctx.user = await ctx.make_user()
    assert (await ctx.claim(token_of(await ctx.issue(key)))).status_code == 200
    data = await ctx.issue(key)
    res = await ctx.claim(token_of(data))
    assert res.status_code == 429
    assert err(res) == "COOLDOWN"
    assert 590 <= int(res.headers["retry-after"]) <= 600
    async with ctx.sessionmaker() as s:
        tok = await s.get(QrToken, data["id"])
        assert tok is not None and tok.used_at is None and tok.used_by is None
    # Someone else can still use the untouched token.
    ctx.user = await ctx.make_user()
    assert (await ctx.claim(token_of(data))).status_code == 200


async def test_cooldown_is_per_store(ctx: Ctx) -> None:
    _, key_a = await ctx.make_store(cooldown_sec=600)
    _, key_b = await ctx.make_store(name="b", cooldown_sec=600)
    ctx.user = await ctx.make_user()
    assert (await ctx.claim(token_of(await ctx.issue(key_a)))).status_code == 200
    assert (await ctx.claim(token_of(await ctx.issue(key_b)))).status_code == 200


async def test_goal_issues_coupon_and_resets(ctx: Ctx) -> None:
    _, key = await ctx.make_store(stamp_goal=3, cooldown_sec=0)
    ctx.user = await ctx.make_user()
    results = [(await ctx.claim(token_of(await ctx.issue(key)))).json() for _ in range(4)]
    assert [(r["count"], r["coupon_issued"]) for r in results] == [
        (1, False),
        (2, False),
        (0, True),
        (1, False),
    ]
    coupons = (await ctx.client.get("/api/me/coupons")).json()
    assert len(coupons) == 1 and coupons[0]["status"] == "active"
    cards = (await ctx.client.get("/api/me/stamp-cards")).json()
    assert [c["count"] for c in cards] == [1]


# --- concurrency (file-backed SQLite: real separate connections) ------------------------


@pytest.fixture
async def file_sessionmaker(tmp_path: Path) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    eng = create_async_engine(
        f"sqlite+aiosqlite:///{(tmp_path / 'race.db').as_posix()}",
        connect_args={"timeout": 15},
    )

    @event.listens_for(eng.sync_engine, "connect")
    def _fk_on(dbapi_conn, _):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield make_sessionmaker(eng)
    await eng.dispose()


@pytest.fixture
async def file_ctx(file_sessionmaker: async_sessionmaker[AsyncSession]) -> AsyncIterator[Ctx]:
    async for c in make_ctx(app, file_sessionmaker):
        yield c


@pytest.mark.parametrize("same_user", [False, True])
async def test_concurrent_double_claim_one_success(
    file_ctx: Ctx, monkeypatch: pytest.MonkeyPatch, same_user: bool
) -> None:
    ctx, n = file_ctx, 4
    _, key = await ctx.make_store(cooldown_sec=600)
    token = token_of(await ctx.issue(key))
    if same_user:
        users = [await ctx.make_user()] * n
    else:
        users = [await ctx.make_user() for _ in range(n)]

    # Hold every request after its (non-locking) pre-check until all have passed it, so
    # all of them believe the token is unused before anyone writes: a real race.
    barrier = asyncio.Barrier(n)
    original = qr_tokens.load_by_hash
    passed = 0

    async def gated(db, token_hash):
        nonlocal passed
        found = await original(db, token_hash)
        passed += 1
        await asyncio.wait_for(barrier.wait(), timeout=10)
        return found

    monkeypatch.setattr(qr_tokens, "load_by_hash", gated)
    responses = await asyncio.gather(*(ctx.claim(token, as_user=u) for u in users))
    assert passed == n

    statuses = sorted(r.status_code for r in responses)
    if same_user:
        # One stamp; the others are idempotent replays (no COOLDOWN, no TOKEN_USED).
        assert statuses == [200] * n
        assert {r.json()["count"] for r in responses} == {1}
        assert sum(r.json()["coupon_issued"] for r in responses) == 0
    else:
        assert statuses == [200] + [409] * (n - 1)
        assert {err(r) for r in responses if r.status_code == 409} == {"TOKEN_USED"}
    async with ctx.sessionmaker() as s:
        assert await s.scalar(select(func.count()).select_from(StampLog)) == 1
        cards = (await s.scalars(select(StampCard))).all()
        assert [c.count for c in cards] == [1]  # losers' card inserts were rolled back
        tok = await s.scalar(select(QrToken))
        assert tok is not None and tok.used_by in {u.id for u in users}


async def test_unique_ledger_blocks_double_stamp_if_update_guard_bypassed(ctx: Ctx) -> None:
    """Second line of defence: a stamp_log already exists for the token."""
    store, key = await ctx.make_store()
    ctx.user = await ctx.make_user()
    data = await ctx.issue(key)
    async with ctx.sessionmaker() as s, s.begin():
        s.add(StampLog(user_id=ctx.user.id, store_id=store.id, qr_token_id=data["id"]))
    res = await ctx.claim(token_of(data))
    assert res.status_code == 409
    assert err(res) == "TOKEN_USED"
    async with ctx.sessionmaker() as s:
        tok = await s.get(QrToken, data["id"])
        assert tok is not None and tok.used_at is None  # whole transaction rolled back


# --- /api/me ----------------------------------------------------------------------------


async def test_me_requires_login(ctx: Ctx) -> None:
    for path in ("/api/me/stamp-cards", "/api/me/coupons"):
        res = await ctx.client.get(path)
        assert res.status_code == 401
        assert err(res) == "UNAUTHORIZED"


async def test_me_returns_only_own_rows(ctx: Ctx) -> None:
    store, key = await ctx.make_store(stamp_goal=1, cooldown_sec=0, reward_text="free coffee")
    alice, bob = await ctx.make_user(), await ctx.make_user()
    assert (await ctx.claim(token_of(await ctx.issue(key)), as_user=alice)).status_code == 200
    ctx.user = bob
    cards = (await ctx.client.get("/api/me/stamp-cards")).json()
    coupons = (await ctx.client.get("/api/me/coupons")).json()
    assert cards == [] and coupons == []

    ctx.user = alice
    cards = (await ctx.client.get("/api/me/stamp-cards")).json()
    assert cards == [
        {
            "store": {"public_id": store.public_id, "name": store.name},
            "count": 0,
            "goal": 1,
            "reward_text": "free coffee",
        }
    ]
    coupons = (await ctx.client.get("/api/me/coupons")).json()
    assert len(coupons) == 1
    assert set(coupons[0]) == {"id", "store", "status", "issued_at"}
    assert coupons[0]["store"] == {"public_id": store.public_id, "name": store.name}
    assert coupons[0]["status"] == "active"


async def test_coupon_expired_status_is_computed(ctx: Ctx) -> None:
    store, _ = await ctx.make_store()
    ctx.user = await ctx.make_user()
    now = utcnow()
    async with ctx.sessionmaker() as s, s.begin():
        s.add_all(
            [
                Coupon(user_id=ctx.user.id, store_id=store.id, expires_at=now - timedelta(1)),
                Coupon(user_id=ctx.user.id, store_id=store.id, expires_at=now + timedelta(1)),
                Coupon(user_id=ctx.user.id, store_id=store.id, expires_at=None),
                Coupon(
                    user_id=ctx.user.id,
                    store_id=store.id,
                    status="used",
                    used_at=now,
                    expires_at=now - timedelta(1),
                ),
            ]
        )
    coupons = (await ctx.client.get("/api/me/coupons")).json()
    assert sorted(c["status"] for c in coupons) == ["active", "active", "expired", "used"]


# --- /api/public ------------------------------------------------------------------------


async def test_public_preview_reveals_store_only_when_valid(ctx: Ctx) -> None:
    store, key = await ctx.make_store()
    valid = token_of(await ctx.issue(key))
    res = await ctx.client.get(f"/api/public/qr/{valid}")
    assert res.status_code == 200
    assert res.json() == {
        "store": {"public_id": store.public_id, "name": store.name},
        "valid": True,
        "reason": None,
    }

    expired = await ctx.issue(key)
    await _expire(ctx, expired["id"])
    used = token_of(await ctx.issue(key))
    ctx.user = await ctx.make_user()
    assert (await ctx.claim(used)).status_code == 200
    cases = {
        token_of(expired): "TOKEN_EXPIRED",
        used: "TOKEN_USED",
        "A" * 43: "TOKEN_INVALID",
        "not-a~token": "TOKEN_INVALID",
    }
    for token, reason in cases.items():
        res = await ctx.client.get(f"/api/public/qr/{token}")
        assert res.status_code == 200
        assert res.json() == {"store": None, "valid": False, "reason": reason}
        assert store.name not in res.text and store.public_id not in res.text
    # Preview never consumes.
    res = await ctx.client.get(f"/api/public/qr/{valid}")
    assert res.json()["valid"] is True


async def test_public_promotions(ctx: Ctx) -> None:
    promo, _ = await ctx.make_store(name="promo", is_promoted=True, promo_text="2x stamps")
    no_text, _ = await ctx.make_store(name="plain-promo", is_promoted=True)
    await ctx.make_store(name="hidden", is_promoted=False, promo_text="secret")
    res = await ctx.client.get("/api/public/promotions")
    assert res.status_code == 200
    assert res.json() == [
        {"store": {"public_id": promo.public_id, "name": "promo"}, "promo_text": "2x stamps"},
        {"store": {"public_id": no_text.public_id, "name": "plain-promo"}, "promo_text": ""},
    ]


async def test_conditional_update_loser_paths(ctx: Ctx) -> None:
    """The rowcount == 0 branch of the atomic consume, hit directly."""
    from ssal_tamp.core.errors import AppError
    from ssal_tamp.services.stamps import _consume

    _, key = await ctx.make_store()
    owner, other = await ctx.make_user(), await ctx.make_user()
    data = await ctx.issue(key)
    token_hash = hash_token(token_of(data))
    async with ctx.sessionmaker() as s:
        assert await _consume(s, token_hash, owner.id, utcnow()) is True
        await s.commit()
        assert await _consume(s, token_hash, owner.id, utcnow()) is False  # idempotent
        with pytest.raises(AppError) as exc:
            await _consume(s, token_hash, other.id, utcnow())
        assert exc.value.code == "TOKEN_USED"
        with pytest.raises(AppError) as exc:
            await _consume(s, hash_token("missing"), other.id, utcnow())
        assert exc.value.code == "TOKEN_INVALID"
    expired = await ctx.issue(key)
    await _expire(ctx, expired["id"])
    async with ctx.sessionmaker() as s:
        with pytest.raises(AppError) as exc:
            await _consume(s, hash_token(token_of(expired)), other.id, utcnow())
        assert exc.value.code == "TOKEN_EXPIRED"


# --- CSRF (real middleware, no bypass) ---------------------------------------------------


@pytest.mark.parametrize("origin", [None, "https://evil.example", "null"])
async def test_claim_without_trusted_origin_is_rejected_and_token_kept(
    ctx: Ctx, origin: str | None
) -> None:
    from httpx import ASGITransport, AsyncClient

    _, key = await ctx.make_store()
    ctx.user = await ctx.make_user()
    data = await ctx.issue(key)  # /api/store/ is exempt (store key, no cookies)
    headers = {} if origin is None else {"Origin": origin}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as raw:
        res = await raw.post("/api/stamps/claim", json={"token": token_of(data)}, headers=headers)
    assert res.status_code == 403
    assert err(res) == "CSRF_REJECTED"
    async with ctx.sessionmaker() as s:
        tok = await s.get(QrToken, data["id"])
        assert tok is not None and tok.used_at is None
        assert await s.scalar(select(func.count()).select_from(StampLog)) == 0
    # The same token still works from the real SPA origin.
    assert (await ctx.claim(token_of(data))).status_code == 200


# --- MySQL deadlock / lock-wait retry ----------------------------------------------------


class _FakeMySQLError(Exception):
    """Shaped like pymysql's OperationalError: args = (errno, message)."""


def _lock_error(code: int):
    from sqlalchemy.exc import OperationalError

    return OperationalError("UPDATE ...", {}, _FakeMySQLError(code, "simulated"))


async def _claim_with_failures(
    ctx: Ctx, monkeypatch: pytest.MonkeyPatch, codes: list[int]
) -> tuple[list[int], object]:
    """Run stamps.claim where the first len(codes) attempts fail with those MySQL errors
    (raised after the card row was written, i.e. mid-transaction)."""
    from ssal_tamp.services import stamps

    _, key = await ctx.make_store()
    user = await ctx.make_user()
    token = token_of(await ctx.issue(key))
    failures = list(codes)
    calls: list[int] = []
    original = stamps._lock_card

    async def flaky(db, user_id, store_id):
        card = await original(db, user_id, store_id)
        calls.append(1)
        if failures:
            raise _lock_error(failures.pop(0))
        return card

    monkeypatch.setattr(stamps, "_lock_card", flaky)
    sleeps: list[float] = []

    async def no_sleep(delay: float) -> None:
        sleeps.append(delay)

    monkeypatch.setattr(stamps, "_sleep", no_sleep)
    async with ctx.sessionmaker() as s:
        try:
            outcome: object = await stamps.claim(s, user, token)
        except Exception as exc:
            outcome = exc
    # Backoff only between attempts, never after the last failure or a success.
    assert len(sleeps) == len(calls) - 1
    assert all(0 < d <= 0.1 for d in sleeps)
    return calls, outcome


@pytest.mark.parametrize(
    "codes", [[1213], [1205], [1213, 1213], [1205, 1213]], ids=["dl", "lw", "dl2", "lw+dl"]
)
async def test_claim_retries_lock_errors(
    ctx: Ctx, monkeypatch: pytest.MonkeyPatch, codes: list[int]
) -> None:
    from ssal_tamp.services.stamps import ClaimResult

    calls, outcome = await _claim_with_failures(ctx, monkeypatch, codes)
    assert len(calls) == len(codes) + 1
    assert isinstance(outcome, ClaimResult) and outcome.count == 1
    async with ctx.sessionmaker() as s:
        assert await s.scalar(select(func.count()).select_from(StampLog)) == 1
        assert [c.count for c in (await s.scalars(select(StampCard))).all()] == [1]


async def test_claim_lock_error_on_every_attempt_surfaces(
    ctx: Ctx, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy.exc import OperationalError

    from ssal_tamp.services.stamps import CLAIM_MAX_ATTEMPTS

    assert CLAIM_MAX_ATTEMPTS == 3
    calls, outcome = await _claim_with_failures(ctx, monkeypatch, [1213, 1205, 1213, 1213])
    assert len(calls) == CLAIM_MAX_ATTEMPTS  # bounded: no 4th attempt
    assert isinstance(outcome, OperationalError)
    async with ctx.sessionmaker() as s:
        assert await s.scalar(select(func.count()).select_from(StampCard)) == 0
        assert (await s.scalar(select(QrToken))).used_at is None  # type: ignore[union-attr]


def test_backoff_is_small_and_jittered() -> None:
    from ssal_tamp.services.stamps import _backoff

    first = {_backoff(1) for _ in range(50)}
    assert all(0.01 <= b <= 0.05 for b in first) and len(first) > 1
    assert all(0.02 <= _backoff(2) <= 0.1 for _ in range(50))


@pytest.mark.parametrize("code", [1062, 2013])
async def test_claim_other_db_errors_not_retried(
    ctx: Ctx, monkeypatch: pytest.MonkeyPatch, code: int
) -> None:
    from sqlalchemy.exc import OperationalError

    calls, outcome = await _claim_with_failures(ctx, monkeypatch, [code])
    assert len(calls) == 1
    assert isinstance(outcome, OperationalError)


# --- issuance cap race (security review L1) ---------------------------------------------


async def test_concurrent_issuance_at_limit_minus_one_single_success(
    file_ctx: Ctx, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reviewer's interleaving, on real separate connections: every request that gets
    past its COUNT waits for all the others to also get past theirs before inserting.
    Without the per-store lock all n would see `limit - 1` and all would succeed; with it
    only one ever reaches the COUNT before the winner commits."""
    ctx, n, limit = file_ctx, 4, 3
    monkeypatch.setattr(get_settings(), "qr_issue_limit_per_hour", limit)
    _, key = await ctx.make_store()
    for _ in range(limit - 1):
        await ctx.issue(key)

    original = qr_tokens.count_recent
    inside = max_inside = 0
    all_inside = asyncio.Event()

    async def gated(db, store_id, now):
        nonlocal inside, max_inside
        result = await original(db, store_id, now)
        inside += 1
        max_inside = max(max_inside, inside)
        if inside == n:
            all_inside.set()
        try:  # hold the COUNT->INSERT window open for the others to join
            await asyncio.wait_for(all_inside.wait(), timeout=0.3)
        except TimeoutError:
            pass
        finally:
            inside -= 1
        return result

    monkeypatch.setattr(qr_tokens, "count_recent", gated)
    responses = await asyncio.gather(
        *(
            ctx.client.post(
                "/api/store/qr-tokens?state=auto", json={"count": 1}, headers={"X-Store-Key": key}
            )
            for _ in range(n)
        )
    )
    assert sorted(r.status_code for r in responses) == [201] + [429] * (n - 1)
    assert {err(r) for r in responses if r.status_code == 429} == {"RATE_LIMITED"}
    assert max_inside == 1  # the store lock kept COUNT->INSERT exclusive
    async with ctx.sessionmaker() as s:
        assert await s.scalar(select(func.count()).select_from(QrToken)) == limit


async def test_issuance_lock_uses_for_update_on_mysql() -> None:
    """On MySQL the per-store lock is a SELECT ... FOR UPDATE on the store row."""
    from unittest.mock import AsyncMock, MagicMock

    from sqlalchemy.dialects import mysql

    db = MagicMock()
    db.get_bind.return_value.dialect.name = "mysql"
    db.execute = AsyncMock()
    await qr_tokens.lock_store_for_issuance(db, 7)
    stmt = db.execute.await_args.args[0]
    sql = str(stmt.compile(dialect=mysql.dialect(), compile_kwargs={"literal_binds": True}))
    assert sql.endswith("FOR UPDATE")
    assert "stores.id = 7" in sql


# --- claim vs. account withdrawal ---------------------------------------------------------


async def _seed_user_with_card_and_coupon(ctx: Ctx) -> tuple[str, object]:
    """A user with a stamp card and a coupon at a goal-1 store; returns (store key, user)."""
    _, key = await ctx.make_store(stamp_goal=1, cooldown_sec=0)
    user = await ctx.make_user()
    first = await ctx.claim(token_of(await ctx.issue(key)), as_user=user)
    assert first.json()["coupon_issued"] is True
    return key, user


async def _user_rows(ctx: Ctx, user_id: str) -> tuple[int, int]:
    async with ctx.sessionmaker() as s:
        cards = await s.scalar(
            select(func.count()).select_from(StampCard).where(StampCard.user_id == user_id)
        )
        coupons = await s.scalar(
            select(func.count()).select_from(Coupon).where(Coupon.user_id == user_id)
        )
    return cards or 0, coupons or 0


async def _withdraw(ctx: Ctx, user) -> None:
    from ssal_tamp.auth.withdrawal import withdraw_user

    async with ctx.sessionmaker() as s:
        assert await withdraw_user(s, user) is not None


async def test_withdrawal_between_precheck_and_writes_blocks_claim(
    file_ctx: Ctx, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Withdrawal commits after the claim's pre-check (claim already authenticated, holds
    no locks yet). The claim must notice at its user lock: 401, nothing written."""
    from ssal_tamp.auth.withdrawal import is_tombstone
    from ssal_tamp.models import User

    ctx = file_ctx
    key, user = await _seed_user_with_card_and_coupon(ctx)
    assert await _user_rows(ctx, user.id) == (1, 1)
    data = await ctx.issue(key)

    original = qr_tokens.load_by_hash

    async def withdraw_mid_claim(db, token_hash):
        found = await original(db, token_hash)
        await _withdraw(ctx, user)  # completes and commits right here
        return found

    monkeypatch.setattr(qr_tokens, "load_by_hash", withdraw_mid_claim)
    res = await ctx.claim(token_of(data), as_user=user)
    assert res.status_code == 401
    assert err(res) == "UNAUTHORIZED"

    assert await _user_rows(ctx, user.id) == (0, 0)  # no orphan card / coupon
    async with ctx.sessionmaker() as s:
        tok = await s.get(QrToken, data["id"])
        assert tok is not None and tok.used_at is None and tok.used_by is None
        assert await s.scalar(select(func.count()).select_from(StampLog)) == 1  # seed only
        tomb = await s.get(User, user.id)
        assert tomb is not None and tomb.deleted_at is not None
        assert is_tombstone(tomb.kakao_id)
    # Someone else can still use the untouched token.
    monkeypatch.setattr(qr_tokens, "load_by_hash", original)
    other = await ctx.make_user()
    assert (await ctx.claim(token_of(data), as_user=other)).status_code == 200


async def test_withdrawal_waits_for_claim_holding_user_lock(
    file_ctx: Ctx, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Opposite order: the claim already holds the user lock, so withdrawal must wait for
    it to commit and then deletes the fresh card/coupon too. No orphans either way."""
    from ssal_tamp.services import stamps

    ctx = file_ctx
    key, user = await _seed_user_with_card_and_coupon(ctx)
    data = await ctx.issue(key)

    original = stamps._lock_active_user
    withdrawal: asyncio.Task | None = None
    finished_early = False

    async def lock_then_race(db, user_id):
        nonlocal withdrawal, finished_early
        await original(db, user_id)
        withdrawal = asyncio.create_task(_withdraw(ctx, user))
        done, _ = await asyncio.wait({withdrawal}, timeout=0.3)
        finished_early = bool(done)

    monkeypatch.setattr(stamps, "_lock_active_user", lock_then_race)
    res = await ctx.claim(token_of(data), as_user=user)
    assert res.status_code == 200 and res.json()["coupon_issued"] is True
    assert withdrawal is not None
    await asyncio.wait_for(withdrawal, timeout=15)
    assert not finished_early  # withdrawal was blocked by the claim's user lock

    assert await _user_rows(ctx, user.id) == (0, 0)


async def test_claim_by_already_withdrawn_user_is_unauthorized(ctx: Ctx) -> None:
    """A stale User object (deleted_at set in the DB) cannot claim, even as a replay."""
    _, key = await ctx.make_store(cooldown_sec=0)
    user = await ctx.make_user()
    data = await ctx.issue(key)
    assert (await ctx.claim(token_of(data), as_user=user)).status_code == 200
    await _withdraw(ctx, user)
    for token in (token_of(data), token_of(await ctx.issue(key))):
        res = await ctx.claim(token, as_user=user)
        assert res.status_code == 401
    assert await _user_rows(ctx, user.id) == (0, 0)


async def test_user_lock_is_shared_lock_on_mysql() -> None:
    from unittest.mock import AsyncMock, MagicMock

    from sqlalchemy.dialects import mysql

    from ssal_tamp.services.stamps import _lock_active_user

    db = MagicMock()
    db.get_bind.return_value.dialect.name = "mysql"
    result = MagicMock()
    result.first.return_value = MagicMock(deleted_at=None)
    db.execute = AsyncMock(return_value=result)
    await _lock_active_user(db, "u1")
    stmt = db.execute.await_args.args[0]
    sql = str(stmt.compile(dialect=mysql.dialect(), compile_kwargs={"literal_binds": True}))
    assert "FROM users" in sql and sql.endswith("LOCK IN SHARE MODE")
