"""Store authentication: `X-Store-Key` header -> Store."""

from dataclasses import dataclass

from fastapi import Depends, Header
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ssal_tamp.core.db import get_session
from ssal_tamp.core.errors import AppError
from ssal_tamp.core.security import hash_token
from ssal_tamp.models import Store, StoreKey
from ssal_tamp.models.base import utcnow
from ssal_tamp.services.store_keys import touch_last_used

STORE_KEY_HEADER = "X-Store-Key"
# Generated keys are "sk_live_" + 43 chars; anything far longer is junk, skip the DB.
_MAX_KEY_LEN = 256


@dataclass(frozen=True)
class StoreKeyAuth:
    store: Store
    key_id: int


async def get_store_key_auth(
    x_store_key: str | None = Header(default=None, alias=STORE_KEY_HEADER),
    db: AsyncSession = Depends(get_session),
) -> StoreKeyAuth:
    """Return the store owning a non-revoked key. Missing, unknown and revoked keys all
    produce the same STORE_KEY_INVALID 401 so callers cannot tell them apart.

    The lookup is by SHA-256 of the key (a unique index), so no plaintext comparison
    happens in Python; keys carry 256 bits of entropy, so a fast hash is sufficient."""
    if not x_store_key or len(x_store_key) > _MAX_KEY_LEN:
        raise AppError.store_key_invalid()
    row = (
        await db.execute(
            select(Store, StoreKey.id, StoreKey.last_used_at)
            .join(StoreKey, StoreKey.store_id == Store.id)
            .where(StoreKey.key_hash == hash_token(x_store_key), StoreKey.revoked_at.is_(None))
        )
    ).first()
    if row is None:
        raise AppError.store_key_invalid()
    store, key_id, last_used_at = row
    await touch_last_used(db, key_id, last_used_at, utcnow())
    return StoreKeyAuth(store=store, key_id=key_id)


async def get_current_store(auth: StoreKeyAuth = Depends(get_store_key_auth)) -> Store:
    return auth.store
