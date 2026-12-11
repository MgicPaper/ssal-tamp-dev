"""QR issuance audit (state/reason), key usage tracking and the owner admin API."""

import re
from collections.abc import AsyncIterator
from datetime import timedelta

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ssal_tamp.core.config import get_settings
from ssal_tamp.core.db import get_session
from ssal_tamp.core.errors import AppError
from ssal_tamp.core.security import generate_token, hash_token
from ssal_tamp.main import app
from ssal_tamp.models import Coupon, QrToken, Store, StoreKey, StoreMember, User
from ssal_tamp.models.base import utcnow
from ssal_tamp.services.members import transfer_ownership
from ssal_tamp.store import deps as store_deps
from tests.stamp_helpers import Ctx, browser_origin, make_ctx, token_of


@pytest.fixture
async def ctx(sessionmaker: async_sessionmaker[AsyncSession]) -> AsyncIterator[Ctx]:
    async for c in make_ctx(app, sessionmaker):
        yield c


def err(res) -> str:
    return res.json()["error"]["code"]


def url(store: Store, suffix: str) -> str:
    return f"/api/admin/stores/{store.public_id}{suffix}"


async def join(ctx: Ctx, store: Store, user: User, role: str = "owner") -> None:
    async with ctx.sessionmaker() as s, s.begin():
        s.add(StoreMember(user_id=user.id, store_id=store.id, role=role))


async def owner_world(ctx: Ctx, **store_kw) -> tuple[Store, str, User]:
    """A store with one device key, and its owner logged in."""
    store, key = await ctx.make_store(**store_kw)
    owner = await ctx.make_user()
    await join(ctx, store, owner)
    ctx.user = owner
    return store, key, owner


async def store_issue(ctx: Ctx, key: str, query: str, body: dict | None = None):
    return await ctx.client.post(
        f"/api/store/qr-tokens{query}", json=body or {}, headers={"X-Store-Key": key}
    )


async def token_rows(ctx: Ctx) -> list[QrToken]:
    async with ctx.sessionmaker() as s:
        return list(await s.scalars(select(QrToken).order_by(QrToken.created_at)))


async def key_row(ctx: Ctx, key: str) -> StoreKey:
    async with ctx.sessionmaker() as s:
        row = await s.scalar(select(StoreKey).where(StoreKey.key_hash == hash_token(key)))
        assert row is not None
        return row


# --- state / reason -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("query", "body", "stored_reason"),
    [
        ("?state=auto", {}, None),
        ("?state=auto", {"reason": None}, None),
        ("?state=manual", {"reason": "결제 오류"}, "결제 오류"),
        ("?state=manual", {"reason": "  앞뒤 공백 \n"}, "앞뒤 공백"),
        ("?state=manual", {"reason": "가"}, "가"),
        ("?state=manual", {"reason": "가" * 200}, "가" * 200),
        ("?state=manual", {"reason": "  " + "a" * 200 + "  "}, "a" * 200),
    ],
)
async def test_state_reason_accepted(
    ctx: Ctx, query: str, body: dict, stored_reason: str | None
) -> None:
    _, key = await ctx.make_store()
    res = await store_issue(ctx, key, query, body)
    assert res.status_code == 201, res.text
    state = query.split("=")[1]
    assert res.json()["state"] == state
    [row] = await token_rows(ctx)
    assert (row.state, row.reason) == (state, stored_reason)


@pytest.mark.parametrize(
    ("query", "body"),
    [
        ("", {}),
        ("", {"reason": "x"}),
        ("?state=", {}),
        ("?state=AUTO", {}),
        ("?state=pos", {}),
        ("?state=manual", {}),
        ("?state=manual", {"reason": None}),
        ("?state=manual", {"reason": ""}),
        ("?state=manual", {"reason": "   "}),
        ("?state=manual", {"reason": "a" * 201}),
        ("?state=manual", {"reason": 5}),
        ("?state=auto", {"reason": "x"}),
        ("?state=auto", {"reason": ""}),
    ],
)
async def test_state_reason_rejected(ctx: Ctx, query: str, body: dict) -> None:
    _, key = await ctx.make_store()
    res = await store_issue(ctx, key, query, body)
    assert (res.status_code, err(res)) == (422, "VALIDATION_ERROR"), res.text
    assert await token_rows(ctx) == []


async def test_bad_key_is_reported_before_bad_state(ctx: Ctx) -> None:
    res = await store_issue(ctx, "nope", "")
    assert (res.status_code, err(res)) == (401, "STORE_KEY_INVALID")


# --- audit columns --------------------------------------------------------------------


async def test_audit_columns_for_each_issuance_path(ctx: Ctx) -> None:
    store, key, owner = await owner_world(ctx)
    before = utcnow()
    assert (await store_issue(ctx, key, "?state=auto")).status_code == 201
    assert (await store_issue(ctx, key, "?state=manual", {"reason": "기기"})).status_code == 201
    res = await ctx.client.post(url(store, "/qr-tokens"), json={"reason": " 점주 "})
    assert res.status_code == 201, res.text
    assert set(res.json()) == {"id", "url", "expires_at", "ttl_seconds", "state"}
    assert res.json()["state"] == "manual"

    key_id = (await key_row(ctx, key)).id
    rows = await token_rows(ctx)
    assert [(r.state, r.reason, r.issued_by_key_id, r.issued_by_user_id) for r in rows] == [
        ("auto", None, key_id, None),
        ("manual", "기기", key_id, None),
        ("manual", "점주", None, owner.id),
    ]
    assert all(r.order_ref is None and r.used_at is None for r in rows)
    assert all(before <= r.created_at <= utcnow() for r in rows)
    assert rows[2].token_hash == hash_token(token_of(res.json()))


async def test_new_tokens_need_exactly_one_issuer(ctx: Ctx) -> None:
    store, key, owner = await owner_world(ctx)
    key_id = (await key_row(ctx, key)).id
    for issuer in ({}, {"issued_by_key_id": key_id, "issued_by_user_id": owner.id}):
        with pytest.raises(ValueError, match="exactly one"):
            async with ctx.sessionmaker() as s, s.begin():
                s.add(_token(store.id, **issuer))
    assert await token_rows(ctx) == []
    # The database itself also refuses two issuers (a bulk UPDATE skips the ORM hook).
    async with ctx.sessionmaker() as s, s.begin():
        s.add(_token(store.id, issued_by_key_id=key_id))
    with pytest.raises(IntegrityError):
        async with ctx.sessionmaker() as s, s.begin():
            await s.execute(update(QrToken).values(issued_by_user_id=owner.id))


def _token(store_id: int, **kw) -> QrToken:
    kw.setdefault("state", "auto")
    kw.setdefault("created_at", utcnow())
    return QrToken(
        token_hash=hash_token(generate_token()),
        store_id=store_id,
        expires_at=kw["created_at"] + timedelta(minutes=5),
        **kw,
    )


async def test_order_ref_unique_per_store_and_nulls_repeat(ctx: Ctx) -> None:
    store, _, owner = await owner_world(ctx)
    other, _ = await ctx.make_store()

    async def add(store_id: int, order_ref: str | None) -> None:
        async with ctx.sessionmaker() as s, s.begin():
            s.add(_token(store_id, issued_by_user_id=owner.id, order_ref=order_ref))

    await add(store.id, None)
    await add(store.id, None)
    await add(store.id, "order-1")
    await add(other.id, "order-1")
    with pytest.raises(IntegrityError):
        await add(store.id, "order-1")
    assert len(await token_rows(ctx)) == 4


# --- last_used_at ---------------------------------------------------------------------


async def test_last_used_at_written_at_most_once_a_minute(
    ctx: Ctx, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, key = await ctx.make_store()
    _, other_key = await ctx.make_store()
    start = utcnow()
    clock = [start]
    monkeypatch.setattr(store_deps, "utcnow", lambda: clock[0])
    assert (await key_row(ctx, key)).last_used_at is None

    async def used_at(offset: float):
        clock[0] = start + timedelta(seconds=offset)
        res = await ctx.client.get("/api/store/qr-tokens/none", headers={"X-Store-Key": key})
        assert res.status_code == 404  # authenticated; the token just does not exist
        return (await key_row(ctx, key)).last_used_at

    assert await used_at(0) == start
    assert await used_at(30) == start
    assert await used_at(59) == start
    assert await used_at(60) == start + timedelta(seconds=60)
    assert await used_at(90) == start + timedelta(seconds=60)
    assert (await key_row(ctx, other_key)).last_used_at is None  # per key

    # Issuing right after the write still works (the dependency committed).
    assert (await store_issue(ctx, key, "?state=auto")).status_code == 201


async def test_revoked_key_does_not_update_last_used_at(ctx: Ctx) -> None:
    _, key = await ctx.make_store()
    async with ctx.sessionmaker() as s, s.begin():
        await s.execute(update(StoreKey).values(revoked_at=utcnow()))
    assert err(await store_issue(ctx, key, "?state=auto")) == "STORE_KEY_INVALID"
    assert (await key_row(ctx, key)).last_used_at is None


# --- authorization --------------------------------------------------------------------

ADMIN_ROUTES = [
    ("GET", "/keys", None),
    ("POST", "/keys", {"label": "k"}),
    ("POST", "/keys/1/revoke", None),
    ("POST", "/qr-tokens", {"reason": "r"}),
    ("GET", "/qr-tokens", None),
    ("GET", "/stats", None),
    ("GET", "/settings", None),
    ("PATCH", "/settings", {"manual_issue_enabled": False}),
    ("POST", "/transfer", {"new_owner_id": "nobody"}),
]


@pytest.mark.parametrize(("method", "suffix", "body"), ADMIN_ROUTES)
async def test_admin_routes_authorization(
    ctx: Ctx, method: str, suffix: str, body: dict | None
) -> None:
    store, _, owner = await owner_world(ctx)
    staff, stranger = await ctx.make_user(), await ctx.make_user()
    await join(ctx, store, staff, "staff")
    other, _ = await ctx.make_store()
    await join(ctx, other, stranger)  # owning another store grants nothing here
    target = url(store, suffix)

    async def call(user: User | None, path: str = target, json: dict | None = body):
        ctx.user = user
        return await ctx.client.request(method, path, json=json)

    refusals = [
        await call(staff),
        await call(stranger),
        await call(owner, f"/api/admin/stores/{generate_token()[:36]}{suffix}"),
    ]
    if body is not None:  # authorization is decided before body validation
        refusals.append(await call(stranger, json={}))
    for res in refusals:
        assert res.status_code == 404, res.text
        assert res.json() == {"error": {"code": "NOT_FOUND", "message": "Not Found"}}

    anonymous = await call(None)
    assert (anonymous.status_code, err(anonymous)) == (401, "UNAUTHORIZED")
    assert await token_rows(ctx) == []

    allowed = await call(owner)
    if suffix == "/transfer":  # got past authorization; the target does not exist
        assert (allowed.status_code, err(allowed)) == (404, "USER_NOT_FOUND")
    else:
        assert allowed.status_code in (200, 201, 204)


async def test_admin_requires_a_real_session(
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    """Without the test override of get_current_user, a cookie-less request is 401."""

    async def _session() -> AsyncIterator[AsyncSession]:
        async with sessionmaker() as s:
            yield s

    app.dependency_overrides[get_session] = _session
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
            for path in ("/api/admin/stores", "/api/admin/stores/x/keys"):
                res = await c.get(path)
                assert (res.status_code, err(res)) == (401, "UNAUTHORIZED")
    finally:
        app.dependency_overrides.clear()


@pytest.mark.parametrize("origin", [None, "https://evil.example"])
async def test_admin_post_needs_trusted_origin(ctx: Ctx, origin: str | None) -> None:
    store, _, _ = await owner_world(ctx)
    assert ctx.client.headers.pop("Origin") == browser_origin()
    headers = {"Origin": origin} if origin else {}
    # Sending a store key does not exempt an admin route.
    for extra in ({}, {"X-Store-Key": "anything"}):
        for suffix, body in (("/keys", {"label": "k"}), ("/qr-tokens", {"reason": "r"})):
            res = await ctx.client.post(url(store, suffix), json=body, headers=headers | extra)
            assert (res.status_code, err(res)) == (403, "CSRF_REJECTED")
        res = await ctx.client.post(url(store, "/keys/1/revoke"), headers=headers | extra)
        assert (res.status_code, err(res)) == (403, "CSRF_REJECTED")
    async with ctx.sessionmaker() as s:
        assert await s.scalar(select(func.count()).select_from(StoreKey)) == 1
        assert await s.scalar(select(StoreKey.revoked_at)) is None
    assert await token_rows(ctx) == []


async def test_my_stores_lists_memberships_with_role(ctx: Ctx) -> None:
    store, _, _ = await owner_world(ctx, name="내 가게")
    second, _ = await ctx.make_store(name="알바 가게")
    await join(ctx, second, ctx.user, "staff")
    await ctx.make_store(name="남의 가게")
    res = await ctx.client.get("/api/admin/stores")
    assert res.json() == [
        {"store": {"public_id": store.public_id, "name": "내 가게"}, "role": "owner"},
        {"store": {"public_id": second.public_id, "name": "알바 가게"}, "role": "staff"},
    ]
    ctx.user = await ctx.make_user()
    assert (await ctx.client.get("/api/admin/stores")).json() == []


# --- keys -----------------------------------------------------------------------------


async def test_key_create_use_list_revoke(ctx: Ctx) -> None:
    store, _, _ = await owner_world(ctx)
    res = await ctx.client.post(url(store, "/keys"), json={"label": "  카운터 태블릿  "})
    assert res.status_code == 201, res.text
    created = res.json()
    assert set(created) == {"id", "label", "key"}
    assert created["label"] == "카운터 태블릿"
    key = created["key"]
    assert key.startswith("sk_live_")
    assert str((await key_row(ctx, key)).id) == created["id"]  # only the hash is stored

    assert (await store_issue(ctx, key, "?state=auto")).status_code == 201

    listed = (await ctx.client.get(url(store, "/keys"))).json()
    assert [k["label"] for k in listed] == ["카운터 태블릿", ""]  # newest first
    assert set(listed[0]) == {"id", "label", "created_at", "revoked_at", "last_used_at"}
    assert listed[0]["last_used_at"] is not None
    assert listed[0]["revoked_at"] is None
    assert key not in str(listed) and hash_token(key) not in str(listed)

    revoke = url(store, f"/keys/{created['id']}/revoke")
    first = await ctx.client.post(revoke)
    assert (first.status_code, first.content) == (204, b"")
    revoked_at = (await key_row(ctx, key)).revoked_at
    assert revoked_at is not None
    res = await store_issue(ctx, key, "?state=auto")
    assert (res.status_code, err(res)) == (401, "STORE_KEY_INVALID")

    assert (await ctx.client.post(revoke)).status_code == 204  # idempotent
    assert (await key_row(ctx, key)).revoked_at == revoked_at


@pytest.mark.parametrize("body", [{}, {"label": ""}, {"label": "   "}, {"label": "a" * 51}])
async def test_key_label_validation(ctx: Ctx, body: dict) -> None:
    store, _, _ = await owner_world(ctx)
    res = await ctx.client.post(url(store, "/keys"), json=body)
    assert (res.status_code, err(res)) == (422, "VALIDATION_ERROR")
    ok = await ctx.client.post(url(store, "/keys"), json={"label": "a" * 50})
    assert ok.status_code == 201


async def test_revoke_cannot_touch_other_stores_keys(ctx: Ctx) -> None:
    store, _, _ = await owner_world(ctx)
    _, other_key = await ctx.make_store()
    other_id = (await key_row(ctx, other_key)).id
    for key_id in (other_id, 999999, "abc", "-1", "9" * 30):
        res = await ctx.client.post(url(store, f"/keys/{key_id}/revoke"))
        assert (res.status_code, err(res)) == (404, "NOT_FOUND"), key_id
    assert (await key_row(ctx, other_key)).revoked_at is None


# --- manual issuance ------------------------------------------------------------------


@pytest.mark.parametrize(
    "body", [{}, {"reason": " "}, {"reason": "a" * 201}, {"reason": "r", "state": "auto"}]
)
async def test_owner_issuance_requires_reason_only(ctx: Ctx, body: dict) -> None:
    store, _, _ = await owner_world(ctx)
    res = await ctx.client.post(url(store, "/qr-tokens"), json=body)
    assert (res.status_code, err(res)) == (422, "VALIDATION_ERROR")
    assert await token_rows(ctx) == []


async def test_owner_can_stamp_their_own_card(ctx: Ctx) -> None:
    store, key, owner = await owner_world(ctx)
    issued = (await ctx.client.post(url(store, "/qr-tokens"), json={"reason": "본인"})).json()
    res = await ctx.claim(token_of(issued))
    assert res.status_code == 200, res.text
    assert res.json()["count"] == 1
    # The device key sees the owner's token like any other of the store.
    status = await ctx.client.get(
        f"/api/store/qr-tokens/{issued['id']}", headers={"X-Store-Key": key}
    )
    assert status.json()["status"] == "claimed"
    [row] = await token_rows(ctx)
    assert (row.used_by, row.issued_by_user_id) == (owner.id, owner.id)


async def test_hourly_cap_is_shared_across_paths(ctx: Ctx, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "qr_issue_limit_per_hour", 3)
    store, key, _ = await owner_world(ctx)
    manual = url(store, "/qr-tokens")
    assert (await store_issue(ctx, key, "?state=auto")).status_code == 201
    assert (await store_issue(ctx, key, "?state=manual", {"reason": "r"})).status_code == 201
    assert (await ctx.client.post(manual, json={"reason": "r"})).status_code == 201
    for res in (
        await store_issue(ctx, key, "?state=auto"),
        await ctx.client.post(manual, json={"reason": "r"}),
    ):
        assert (res.status_code, err(res)) == (429, "RATE_LIMITED")
        assert int(res.headers["Retry-After"]) > 0
    assert len(await token_rows(ctx)) == 3


# --- manual issuance switch --------------------------------------------------------------


async def test_owner_switches_manual_issuance_off_and_on(ctx: Ctx) -> None:
    store, key, _ = await owner_world(ctx)
    _, other_key = await ctx.make_store()
    settings = url(store, "/settings")

    async def manual() -> list:
        return [
            await store_issue(ctx, key, "?state=manual", {"reason": "r"}),
            await ctx.client.post(url(store, "/qr-tokens"), json={"reason": "r"}),
        ]

    assert (await ctx.client.get(settings)).json()["manual_issue_enabled"] is True  # default
    [pending, _] = await manual()

    for _ in range(2):  # idempotent
        res = await ctx.client.patch(settings, json={"manual_issue_enabled": False})
        assert (res.status_code, res.json()["manual_issue_enabled"]) == (200, False)
    assert (await ctx.client.get(settings)).json()["manual_issue_enabled"] is False
    for res in await manual():
        assert (res.status_code, err(res)) == (403, "MANUAL_DISABLED")
    assert len(await token_rows(ctx)) == 2
    # Untouched: automatic issuance, other stores, and QRs that were already out.
    assert (await store_issue(ctx, key, "?state=auto")).status_code == 201
    assert (await store_issue(ctx, other_key, "?state=manual", {"reason": "r"})).status_code == 201
    assert (await ctx.claim(token_of(pending.json()))).status_code == 200

    res = await ctx.client.patch(settings, json={"manual_issue_enabled": True})
    assert res.json()["manual_issue_enabled"] is True
    assert [r.status_code for r in await manual()] == [201, 201]


@pytest.mark.parametrize(
    "body", [{}, {"manual_issue_enabled": None}, {"manual_issue_enabled": "false"}]
)
async def test_manual_switch_validation(ctx: Ctx, body: dict) -> None:
    store, _, _ = await owner_world(ctx)
    res = await ctx.client.patch(url(store, "/settings"), json=body)
    assert (res.status_code, err(res)) == (422, "VALIDATION_ERROR")


async def test_manual_switch_needs_trusted_origin(ctx: Ctx) -> None:
    store, _, _ = await owner_world(ctx)
    res = await ctx.client.patch(
        url(store, "/settings"),
        json={"manual_issue_enabled": False},
        headers={"Origin": "https://evil.example"},
    )
    assert (res.status_code, err(res)) == (403, "CSRF_REJECTED")
    assert (await ctx.client.get(url(store, "/settings"))).json()["manual_issue_enabled"] is True


# --- store settings / ownership ----------------------------------------------------------


async def test_owner_updates_only_the_settings_they_send(ctx: Ctx) -> None:
    store, _, _ = await owner_world(ctx, name="옛 이름", stamp_goal=10, cooldown_sec=600)
    other, _ = await ctx.make_store(name="남의 가게")
    settings = url(store, "/settings")
    current = {
        "name": "옛 이름",
        "stamp_goal": 10,
        "cooldown_sec": 600,
        "manual_issue_enabled": True,
    }
    assert (await ctx.client.get(settings)).json() == current
    for change, stored in (
        ({"name": "  새 이름 "}, {"name": "새 이름"}),
        ({"stamp_goal": 50}, None),
        ({"cooldown_sec": 0}, None),
        ({"stamp_goal": 1, "cooldown_sec": 604800, "name": "가" * 100}, None),
    ):
        current |= stored or change
        res = await ctx.client.patch(settings, json=change)
        assert (res.status_code, res.json()) == (200, current)
        assert (await ctx.client.get(settings)).json() == current
    [mine] = (await ctx.client.get("/api/admin/stores")).json()
    assert mine["store"]["name"] == "가" * 100
    async with ctx.sessionmaker() as s:
        assert (await s.get(Store, other.id)).name == "남의 가게"


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"name": ""},
        {"name": "   "},
        {"name": "a" * 101},
        {"name": None},
        {"stamp_goal": 0},
        {"stamp_goal": 51},
        {"stamp_goal": "5"},
        {"stamp_goal": 5.5},
        {"stamp_goal": None},
        {"cooldown_sec": -1},
        {"cooldown_sec": 604801},
        {"cooldown_sec": True},
        {"name": "ok", "stamp_goal": 0},
        {"is_promoted": True},
        {"public_id": "x"},
    ],
)
async def test_settings_validation_changes_nothing(ctx: Ctx, body: dict) -> None:
    store, _, _ = await owner_world(ctx)
    before = (await ctx.client.get(url(store, "/settings"))).json()
    res = await ctx.client.patch(url(store, "/settings"), json=body)
    assert (res.status_code, err(res)) == (422, "VALIDATION_ERROR")
    assert (await ctx.client.get(url(store, "/settings"))).json() == before


async def test_goal_and_cooldown_changes_apply_to_the_next_claim(ctx: Ctx) -> None:
    store, key, _ = await owner_world(ctx, stamp_goal=10, cooldown_sec=0)
    customer = await ctx.make_user()

    async def claim():
        return await ctx.claim(token_of(await ctx.issue(key)), as_user=customer)

    for _ in range(4):
        assert (await claim()).status_code == 200
    await ctx.client.patch(url(store, "/settings"), json={"cooldown_sec": 600})
    assert err(await claim()) == "COOLDOWN"
    await ctx.client.patch(url(store, "/settings"), json={"cooldown_sec": 0, "stamp_goal": 3})
    # Already past the new goal: the coupon comes with the next stamp, the rest is kept.
    res = (await claim()).json()
    assert (res["count"], res["goal"], res["coupon_issued"]) == (2, 3, True)


async def test_transfer_replaces_only_the_calling_owner(ctx: Ctx) -> None:
    store, key, owner = await owner_world(ctx)
    partner, successor = await ctx.make_user(), await ctx.make_user()
    await join(ctx, store, partner)
    await join(ctx, store, successor, "staff")  # promoted, not duplicated
    other, _ = await ctx.make_store()
    await join(ctx, other, owner)

    res = await ctx.client.post(url(store, "/transfer"), json={"new_owner_id": successor.id})
    assert (res.status_code, res.content) == (204, b"")
    async with ctx.sessionmaker() as s:
        rows = await s.execute(select(StoreMember.store_id, StoreMember.user_id, StoreMember.role))
        assert {tuple(r) for r in rows} == {
            (store.id, partner.id, "owner"),
            (store.id, successor.id, "owner"),
            (other.id, owner.id, "owner"),
        }
    # The old owner is out at once; the device keeps working.
    for res in (
        await ctx.client.get(url(store, "/settings")),
        await ctx.client.post(url(store, "/transfer"), json={"new_owner_id": owner.id}),
    ):
        assert (res.status_code, err(res)) == (404, "NOT_FOUND")
    assert (await store_issue(ctx, key, "?state=auto")).status_code == 201
    ctx.user = successor
    assert (await ctx.client.get(url(store, "/settings"))).status_code == 200


async def test_transfer_to_an_unusable_target_changes_nothing(ctx: Ctx) -> None:
    store, _, owner = await owner_world(ctx)
    async with ctx.sessionmaker() as s, s.begin():
        gone = User(kakao_id="deleted:x", deleted_at=utcnow())
        s.add(gone)
    for target, status, code in (
        ("nobody", 404, "USER_NOT_FOUND"),
        (gone.id, 404, "USER_NOT_FOUND"),
        (owner.id, 422, "VALIDATION_ERROR"),
        ("", 422, "VALIDATION_ERROR"),
        ("x" * 37, 422, "VALIDATION_ERROR"),
        (None, 422, "VALIDATION_ERROR"),
    ):
        res = await ctx.client.post(url(store, "/transfer"), json={"new_owner_id": target})
        assert (res.status_code, err(res)) == (status, code), target
    async with ctx.sessionmaker() as s:
        assert [m.user_id for m in await s.scalars(select(StoreMember))] == [owner.id]


async def test_stale_owner_cannot_transfer(ctx: Ctx) -> None:
    """The membership is re-checked while transferring, not only when authorizing."""
    store, _, _ = await owner_world(ctx)
    former, target = await ctx.make_user(), await ctx.make_user()
    async with ctx.sessionmaker() as s:
        with pytest.raises(AppError) as exc:
            await transfer_ownership(s, store.id, former.id, target.id)
        assert exc.value.code == "NOT_FOUND"
    async with ctx.sessionmaker() as s:
        assert await s.get(StoreMember, (target.id, store.id)) is None


# --- issuance log ---------------------------------------------------------------------


async def test_issuance_log_entries(ctx: Ctx) -> None:
    store, key, owner = await owner_world(ctx)
    async with ctx.sessionmaker() as s, s.begin():
        await s.execute(update(StoreKey).values(label="POS 1"))
    now = utcnow()
    key_id = (await key_row(ctx, key)).id
    async with ctx.sessionmaker() as s, s.begin():
        nameless = User(kakao_id="nameless")
        s.add(nameless)
        await s.flush()
        s.add_all(
            [
                _token(store.id, issued_by_key_id=key_id, created_at=now - timedelta(hours=3)),
                _token(
                    store.id,
                    issued_by_user_id=owner.id,
                    state="manual",
                    reason="서비스",
                    created_at=now - timedelta(minutes=2),
                    used_at=now,
                    used_by=owner.id,
                ),
                _token(
                    store.id,
                    issued_by_user_id=nameless.id,
                    state="manual",
                    reason="r",
                    created_at=now,
                ),
            ]
        )
    res = await ctx.client.get(url(store, "/qr-tokens"))
    assert res.status_code == 200, res.text
    entries = res.json()
    assert set(entries[0]) == {
        "id",
        "state",
        "reason",
        "issued_by",
        "created_at",
        "status",
        "claimed_at",
        "claimed_by",
    }
    assert [(e["state"], e["reason"], e["issued_by"], e["status"]) for e in entries] == [
        ("manual", "r", {"kind": "user", "label": "점주"}, "issued"),
        ("manual", "서비스", {"kind": "user", "label": "n"}, "claimed"),
        ("auto", None, {"kind": "key", "label": "POS 1"}, "expired"),
    ]
    assert [e["claimed_at"] is None for e in entries] == [True, False, True]
    assert [e["claimed_by"] is None for e in entries] == [True, False, True]


async def test_issuance_log_shows_claimer_only_as_a_per_store_code(ctx: Ctx) -> None:
    store, key, owner = await owner_world(ctx)
    other, other_key = await ctx.make_store()
    await join(ctx, other, owner)
    alice, bob = await ctx.make_user(), await ctx.make_user()
    async with ctx.sessionmaker() as s, s.begin():
        await s.execute(update(Store).values(cooldown_sec=0))
    for k, user in ((key, alice), (key, alice), (key, bob), (other_key, alice)):
        assert (await ctx.claim(token_of(await ctx.issue(k)), as_user=user)).status_code == 200

    res = await ctx.client.get(url(store, "/qr-tokens"))
    bob_code, *alice_codes = [e["claimed_by"]["code"] for e in res.json()]
    assert len(set(alice_codes)) == 1 and bob_code != alice_codes[0]
    assert re.fullmatch(r"[A-HJ-NP-Z2-9]{6}", bob_code)
    [elsewhere] = (await ctx.client.get(url(other, "/qr-tokens"))).json()
    assert elsewhere["claimed_by"]["code"] not in alice_codes
    for user in (alice, bob):
        assert user.id not in res.text and user.kakao_id not in res.text
    # Automatic claims count nothing and never warn.
    assert {(e["claimed_by"]["manual_claims_7d"], e["claimed_by"]["repeat_warning"])
            for e in res.json()} == {(0, False)}  # fmt: skip


async def test_issuance_log_warns_about_repeated_manual_claims(ctx: Ctx) -> None:
    store, _, owner = await owner_world(ctx)
    other, _ = await ctx.make_store()
    alice, bob = await ctx.make_user(), await ctx.make_user()
    start = utcnow() - timedelta(days=60)

    def claimed(days: float, user: User, state: str = "manual", store_id: int = store.id):
        at = start + timedelta(days=days)
        return _token(
            store_id,
            issued_by_user_id=owner.id,
            state=state,
            reason="r" if state == "manual" else None,
            created_at=at,
            used_at=at,
            used_by=user.id,
        )

    async with ctx.sessionmaker() as s, s.begin():
        s.add_all(
            [
                claimed(0, alice),
                claimed(1, alice),
                claimed(2, bob),  # another customer
                claimed(3, alice, store_id=other.id),  # another store
                claimed(4, alice, "auto"),
                claimed(5, alice),  # 3rd within 7 days
                claimed(6, alice, "auto"),  # counts 3 but is not manual itself
                claimed(7, alice),  # day 0 is exactly 7 days old: out of the window
                claimed(30, alice),
                _token(store.id, issued_by_user_id=owner.id, state="manual", reason="unclaimed"),
            ]
        )

    expected = [
        None,
        (1, False),
        (3, True),
        (3, False),
        (3, True),
        (2, False),
        (1, False),
        (2, False),
        (1, False),
    ]

    def seen(entries: list[dict]) -> list[tuple | None]:
        return [
            (c["manual_claims_7d"], c["repeat_warning"]) if (c := e["claimed_by"]) else None
            for e in entries
        ]

    entries = (await ctx.client.get(url(store, "/qr-tokens"))).json()
    assert seen(entries) == expected
    # Claims outside the requested page still count.
    page = (
        await ctx.client.get(url(store, f"/qr-tokens?limit=1&before={entries[3]['id']}"))
    ).json()
    assert seen(page) == [(3, True)]


async def test_issuance_log_pagination(ctx: Ctx) -> None:
    store, _, owner = await owner_world(ctx)
    other, _ = await ctx.make_store()
    now = utcnow()
    async with ctx.sessionmaker() as s, s.begin():
        # Pairs share a timestamp, so the cursor must break ties by id.
        mine = [
            _token(store.id, issued_by_user_id=owner.id, created_at=now - timedelta(seconds=i // 2))
            for i in range(7)
        ]
        theirs = _token(other.id, issued_by_user_id=owner.id)
        s.add_all([*mine, theirs])
    expected = [t.id for t in sorted(mine, key=lambda t: (t.created_at, t.id), reverse=True)]

    seen: list[str] = []
    query = "?limit=3"
    for size in (3, 3, 1, 0):
        page = (await ctx.client.get(url(store, f"/qr-tokens{query}"))).json()
        assert len(page) == size
        seen += [e["id"] for e in page]
        if page:
            query = f"?limit=3&before={page[-1]['id']}"
    assert seen == expected
    assert len((await ctx.client.get(url(store, "/qr-tokens?limit=100"))).json()) == 7

    for bad in ("limit=0", "limit=101", "limit=x", "before=nope", f"before={theirs.id}"):
        res = await ctx.client.get(url(store, f"/qr-tokens?{bad}"))
        assert (res.status_code, err(res)) == (422, "VALIDATION_ERROR"), bad


async def test_issuance_log_default_limit(ctx: Ctx) -> None:
    store, _, owner = await owner_world(ctx)
    async with ctx.sessionmaker() as s, s.begin():
        s.add_all([_token(store.id, issued_by_user_id=owner.id) for _ in range(51)])
    assert len((await ctx.client.get(url(store, "/qr-tokens"))).json()) == 50


# --- stats ----------------------------------------------------------------------------


async def test_stats_numbers(ctx: Ctx) -> None:
    store, _, owner = await owner_world(ctx)
    other, _ = await ctx.make_store()
    now = utcnow()
    day = timedelta(days=1)

    def token(state: str, age: timedelta, *, claimed: bool = False, store_id: int = store.id):
        used = {"used_at": now - age, "used_by": owner.id} if claimed else {}
        return _token(
            store_id, issued_by_user_id=owner.id, state=state, created_at=now - age, **used
        )

    def coupon(age: timedelta, store_id: int = store.id) -> Coupon:
        return Coupon(user_id=owner.id, store_id=store_id, issued_at=now - age)

    async with ctx.sessionmaker() as s, s.begin():
        s.add_all(
            [
                *[token("auto", day, claimed=True) for _ in range(2)],
                *[token("auto", day) for _ in range(3)],
                token("manual", 2 * day, claimed=True),
                token("manual", 2 * day),
                token("auto", 10 * day, claimed=True),
                token("manual", 89 * day),
                token("manual", 91 * day, claimed=True),
                token("auto", day, claimed=True, store_id=other.id),
                coupon(day),
                coupon(30 * day),
                coupon(day, other.id),
            ]
        )

    async def stats(query: str) -> dict:
        res = await ctx.client.get(url(store, f"/stats{query}"))
        assert res.status_code == 200, res.text
        return res.json()

    week = {
        "days": 7,
        "issued": {"auto": 5, "manual": 2},
        "claimed": {"auto": 2, "manual": 1},
        "coupons_issued": 1,
    }
    assert await stats("") == week
    assert await stats("?days=7") == week
    assert await stats("?days=90") == {
        "days": 90,
        "issued": {"auto": 6, "manual": 3},
        "claimed": {"auto": 3, "manual": 1},
        "coupons_issued": 2,
    }
    for bad in ("0", "91", "x"):
        res = await ctx.client.get(url(store, f"/stats?days={bad}"))
        assert (res.status_code, err(res)) == (422, "VALIDATION_ERROR")


async def test_stats_empty_store(ctx: Ctx) -> None:
    store, _, _ = await owner_world(ctx)
    assert (await ctx.client.get(url(store, "/stats?days=1"))).json() == {
        "days": 1,
        "issued": {"auto": 0, "manual": 0},
        "claimed": {"auto": 0, "manual": 0},
        "coupons_issued": 0,
    }


# --- single token status --------------------------------------------------------------


async def test_admin_token_status_follows_the_token(ctx: Ctx) -> None:
    store, _, owner = await owner_world(ctx)
    issued = (await ctx.client.post(url(store, "/qr-tokens"), json={"reason": "r"})).json()
    path = url(store, f"/qr-tokens/{issued['id']}")

    res = await ctx.client.get(path)
    assert res.json() == {"id": issued["id"], "status": "issued", "claimed_at": None}

    assert (await ctx.claim(token_of(issued))).status_code == 200
    claimed = (await ctx.client.get(path)).json()
    assert claimed["status"] == "claimed" and claimed["claimed_at"] is not None

    async with ctx.sessionmaker() as s, s.begin():
        expired = _token(
            store.id, issued_by_user_id=owner.id, created_at=utcnow() - timedelta(hours=1)
        )
        s.add(expired)
    res = await ctx.client.get(url(store, f"/qr-tokens/{expired.id}"))
    assert res.json()["status"] == "expired"


async def test_admin_token_status_authorization_and_scoping(ctx: Ctx) -> None:
    store, _, owner = await owner_world(ctx)
    other, _ = await ctx.make_store()
    await join(ctx, other, owner)  # even the same owner cannot read across stores
    staff, stranger = await ctx.make_user(), await ctx.make_user()
    await join(ctx, store, staff, "staff")
    issued = (await ctx.client.post(url(store, "/qr-tokens"), json={"reason": "r"})).json()
    path = url(store, f"/qr-tokens/{issued['id']}")

    for wrong in (url(other, f"/qr-tokens/{issued['id']}"), url(store, "/qr-tokens/nope")):
        res = await ctx.client.get(wrong)
        assert (res.status_code, err(res)) == (404, "TOKEN_INVALID")
    for user in (staff, stranger):
        ctx.user = user
        res = await ctx.client.get(path)
        assert (res.status_code, err(res)) == (404, "NOT_FOUND")
    ctx.user = None
    res = await ctx.client.get(path)
    assert (res.status_code, err(res)) == (401, "UNAUTHORIZED")
