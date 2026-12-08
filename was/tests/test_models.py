from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import inspect, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from ssal_tamp.core.security import generate_token, hash_token
from ssal_tamp.models import (
    Base,
    Coupon,
    QrToken,
    StampCard,
    StampLog,
    Store,
    StoreKey,
    User,
)
from ssal_tamp.scripts.seed import seed_demo_store

EXPECTED_TABLES = {
    "users",
    "stores",
    "store_keys",
    "qr_tokens",
    "stamp_cards",
    "stamp_logs",
    "coupons",
    "sessions",
    "store_members",
}


def _unique_cols(insp, table: str) -> set[tuple[str, ...]]:
    return {tuple(u["column_names"]) for u in insp.get_unique_constraints(table)}


async def test_create_all_tables_and_constraints(engine: AsyncEngine) -> None:
    assert set(Base.metadata.tables) == EXPECTED_TABLES

    def check(sync_conn) -> None:
        insp = inspect(sync_conn)
        assert set(insp.get_table_names()) == EXPECTED_TABLES
        assert ("kakao_id",) in _unique_cols(insp, "users")
        assert ("public_id",) in _unique_cols(insp, "stores")
        assert ("key_hash",) in _unique_cols(insp, "store_keys")
        assert ("token_hash",) in _unique_cols(insp, "qr_tokens")
        assert ("qr_token_id",) in _unique_cols(insp, "stamp_logs")
        assert ("token_hash",) in _unique_cols(insp, "sessions")
        assert insp.get_pk_constraint("stamp_cards")["constrained_columns"] == [
            "user_id",
            "store_id",
        ]

    async with engine.connect() as conn:
        await conn.run_sync(check)


async def _make_world(s: AsyncSession) -> tuple[User, Store, QrToken]:
    user = User(kakao_id="12345", nickname="tester")
    store = Store(name="카페")
    s.add_all([user, store])
    await s.flush()
    token = QrToken(
        token_hash=hash_token(generate_token()),
        store_id=store.id,
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
        state="manual",
        issued_by_user_id=user.id,
    )
    s.add(token)
    await s.flush()
    return user, store, token


async def test_public_ids_and_utc_roundtrip(
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    async with sessionmaker() as s, s.begin():
        user, store, token = await _make_world(s)
        ids = (user.id, store.public_id, token.id)
    assert all(len(i) == 36 for i in ids)

    async with sessionmaker() as s:
        got = await s.scalar(select(QrToken).where(QrToken.id == token.id))
        assert got is not None
        assert got.expires_at.tzinfo is UTC
        assert got.created_at.tzinfo is UTC


async def test_stamp_log_qr_token_unique(sessionmaker: async_sessionmaker[AsyncSession]) -> None:
    async with sessionmaker() as s, s.begin():
        user, store, token = await _make_world(s)
        s.add(StampLog(user_id=user.id, store_id=store.id, qr_token_id=token.id))
        s.add(StampCard(user_id=user.id, store_id=store.id, count=1))
        s.add(Coupon(user_id=user.id, store_id=store.id))

    with pytest.raises(IntegrityError):
        async with sessionmaker() as s, s.begin():
            s.add(StampLog(user_id=user.id, store_id=store.id, qr_token_id=token.id))


async def test_token_hash_unique(sessionmaker: async_sessionmaker[AsyncSession]) -> None:
    async with sessionmaker() as s, s.begin():
        _, store, token = await _make_world(s)
        dup_hash, store_id, user_id = token.token_hash, store.id, token.issued_by_user_id

    with pytest.raises(IntegrityError):
        async with sessionmaker() as s, s.begin():
            s.add(
                QrToken(
                    token_hash=dup_hash,
                    store_id=store_id,
                    expires_at=datetime.now(UTC),
                    state="manual",
                    issued_by_user_id=user_id,
                )
            )


async def test_naive_datetime_rejected(sessionmaker: async_sessionmaker[AsyncSession]) -> None:
    with pytest.raises(Exception, match="naive datetime"):
        async with sessionmaker() as s, s.begin():
            s.add(User(kakao_id="1", created_at=datetime(2026, 1, 1)))


async def test_seed_stores_only_key_hash(sessionmaker: async_sessionmaker[AsyncSession]) -> None:
    store, key = await seed_demo_store(sessionmaker, "데모 카페")
    assert key.startswith("sk_live_")
    async with sessionmaker() as s:
        sk = await s.scalar(select(StoreKey).where(StoreKey.store_id == store.id))
        assert sk is not None
        assert sk.key_hash == hash_token(key)
        assert key not in sk.key_hash
