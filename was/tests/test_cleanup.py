"""scripts.cleanup: only stale unused tokens and long-dead sessions are deleted."""

from datetime import timedelta

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ssal_tamp.core.security import generate_token, hash_token
from ssal_tamp.models import QrToken, Session, StampCard, StampLog, Store, User
from ssal_tamp.models.base import utcnow
from ssal_tamp.scripts import cleanup as cleanup_mod
from ssal_tamp.scripts.cleanup import cleanup


def _token(
    store_id: int, issuer: str, *, expired_ago: timedelta, used_by: str | None = None
) -> QrToken:
    now = utcnow()
    return QrToken(
        token_hash=hash_token(generate_token()),
        store_id=store_id,
        state="manual",
        issued_by_user_id=issuer,
        expires_at=now - expired_ago,
        used_at=(now - expired_ago - timedelta(minutes=1)) if used_by else None,
        used_by=used_by,
        created_at=now - expired_ago - timedelta(minutes=5),
    )


def _session(user_id: str, *, expires_in: timedelta, revoked_ago: timedelta | None = None):
    now = utcnow()
    return Session(
        user_id=user_id,
        token_hash=hash_token(generate_token()),
        expires_at=now + expires_in,
        revoked_at=(now - revoked_ago) if revoked_ago is not None else None,
    )


async def _ids(s: AsyncSession, model) -> set:
    return set((await s.scalars(select(model.id))).all())


async def test_cleanup_deletes_only_stale_rows(
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    d = timedelta(days=1)
    async with sessionmaker() as s, s.begin():
        store = Store(name="s")
        user = User(kakao_id="k1")
        s.add_all([store, user])
        await s.flush()
        old_unused = _token(store.id, user.id, expired_ago=8 * d)
        recent_unused = _token(store.id, user.id, expired_ago=6 * d)
        live = _token(store.id, user.id, expired_ago=-timedelta(minutes=5))
        old_used = _token(store.id, user.id, expired_ago=30 * d, used_by=user.id)
        # Defensive case: unused but referenced by the ledger -> must survive (FK).
        old_unused_logged = _token(store.id, user.id, expired_ago=30 * d)
        s.add_all([old_unused, recent_unused, live, old_used, old_unused_logged])
        await s.flush()
        s.add_all(
            [
                StampLog(user_id=user.id, store_id=store.id, qr_token_id=old_used.id),
                StampLog(user_id=user.id, store_id=store.id, qr_token_id=old_unused_logged.id),
                StampCard(user_id=user.id, store_id=store.id, count=2),
            ]
        )
        sess_expired_old = _session(user.id, expires_in=-8 * d)
        sess_expired_recent = _session(user.id, expires_in=-6 * d)
        sess_revoked_old = _session(user.id, expires_in=50 * d, revoked_ago=8 * d)
        sess_revoked_recent = _session(user.id, expires_in=50 * d, revoked_ago=d)
        sess_active = _session(user.id, expires_in=50 * d)
        s.add_all(
            [
                sess_expired_old,
                sess_expired_recent,
                sess_revoked_old,
                sess_revoked_recent,
                sess_active,
            ]
        )

    dry = await cleanup(sessionmaker, days=7, token_days=7, dry_run=True)
    assert (dry.qr_tokens, dry.sessions) == (1, 2)
    async with sessionmaker() as s:
        assert len(await _ids(s, QrToken)) == 5  # dry run deletes nothing

    result = await cleanup(sessionmaker, days=7, token_days=7)
    assert (result.qr_tokens, result.sessions) == (1, 2)
    async with sessionmaker() as s:
        assert await _ids(s, QrToken) == {
            recent_unused.id,
            live.id,
            old_used.id,
            old_unused_logged.id,
        }
        assert await _ids(s, Session) == {
            sess_expired_recent.id,
            sess_revoked_recent.id,
            sess_active.id,
        }
        # Nothing else touched.
        assert await s.scalar(select(func.count()).select_from(StampLog)) == 2
        used = await s.get(QrToken, old_used.id)
        assert used is not None and used.used_by == user.id
        assert (await s.get(StampCard, (user.id, store.id))).count == 2  # type: ignore[union-attr]

    again = await cleanup(sessionmaker, days=7, token_days=7)  # idempotent
    assert (again.qr_tokens, again.sessions) == (0, 0)


async def test_cleanup_batches(
    sessionmaker: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cleanup_mod, "BATCH_SIZE", 2)
    async with sessionmaker() as s, s.begin():
        store = Store(name="s")
        user = User(kakao_id="k1")
        s.add_all([store, user])
        await s.flush()
        s.add_all([_token(store.id, user.id, expired_ago=timedelta(days=10)) for _ in range(5)])
    result = await cleanup(sessionmaker, days=7, token_days=7)
    assert result.qr_tokens == 5
    async with sessionmaker() as s:
        assert await s.scalar(select(func.count()).select_from(QrToken)) == 0


async def test_cleanup_rejects_negative_days(
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    with pytest.raises(ValueError, match="days"):
        await cleanup(sessionmaker, days=-1)


async def test_cleanup_keeps_unused_tokens_for_the_audit_window(
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    """By default unused tokens survive as long as the longest stats window (90 days)."""
    async with sessionmaker() as s, s.begin():
        store = Store(name="s")
        user = User(kakao_id="k1")
        s.add_all([store, user])
        await s.flush()
        kept = _token(store.id, user.id, expired_ago=timedelta(days=89))
        s.add_all([kept, _token(store.id, user.id, expired_ago=timedelta(days=91))])

    assert (await cleanup(sessionmaker)).qr_tokens == 1
    async with sessionmaker() as s:
        assert await _ids(s, QrToken) == {kept.id}
    with pytest.raises(ValueError, match="days"):
        await cleanup(sessionmaker, token_days=-1)
