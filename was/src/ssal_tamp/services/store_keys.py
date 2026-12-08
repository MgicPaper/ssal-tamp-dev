"""Store keys: generation and usage tracking."""

from datetime import datetime, timedelta

from sqlalchemy import or_, update
from sqlalchemy.ext.asyncio import AsyncSession

from ssal_tamp.core.security import generate_token, hash_token
from ssal_tamp.models import StoreKey

STORE_KEY_PREFIX = "sk_live_"
LAST_USED_RESOLUTION = timedelta(minutes=1)


def new_store_key(store_id: int, label: str) -> tuple[StoreKey, str]:
    """Return an unsaved key row (hash only) and the plaintext to show once."""
    plaintext = STORE_KEY_PREFIX + generate_token()
    return StoreKey(store_id=store_id, key_hash=hash_token(plaintext), label=label), plaintext


async def touch_last_used(
    db: AsyncSession, key_id: int, last_used_at: datetime | None, now: datetime
) -> None:
    """Record a successful authentication, writing at most once per minute per key.
    The caller's already-read value skips the write; the WHERE clause repeats the check so
    concurrent requests do not each rewrite the row. Commits only when it writes."""
    stale_before = now - LAST_USED_RESOLUTION
    if last_used_at is not None and last_used_at > stale_before:
        return
    await db.execute(
        update(StoreKey)
        .where(
            StoreKey.id == key_id,
            or_(StoreKey.last_used_at.is_(None), StoreKey.last_used_at <= stale_before),
        )
        .values(last_used_at=now)
        .execution_options(synchronize_session=False)
    )
    await db.commit()
