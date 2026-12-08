"""Account withdrawal (ARCHITECTURE.md 3-1, I2 option B).

Withdrawal is irreversible. In one transaction the user's sessions are revoked, their
stamp cards, coupons and store memberships are deleted, `kakao_id` is replaced with a
non-identifying tombstone, `nickname` is cleared and `deleted_at` is set. Store keys are
store assets and keep working. `stamp_logs` and
`qr_tokens.used_by` keep pointing at the (now anonymous) tombstone user for store
statistics. Because the real Kakao id is gone, a later login with the same Kakao account
creates a brand-new user that starts from zero.

Kakao ids are only logged as a short SHA-256 prefix (`kakao_ref`).
"""

import hashlib
import logging
import uuid

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ssal_tamp.models import Coupon, Session, StampCard, StoreMember, User
from ssal_tamp.models.base import utcnow

logger = logging.getLogger(__name__)

# Real Kakao ids are numeric; this prefix can never collide with one, and dev login
# refuses kakao_ids that start with it.
TOMBSTONE_PREFIX = "deleted:"


def tombstone_kakao_id() -> str:
    return f"{TOMBSTONE_PREFIX}{uuid.uuid4().hex}"


def is_tombstone(kakao_id: str) -> bool:
    return kakao_id.startswith(TOMBSTONE_PREFIX)


def kakao_ref(kakao_id: str) -> str:
    """Log-safe reference to a Kakao id."""
    return hashlib.sha256(kakao_id.encode("utf-8")).hexdigest()[:12]


async def scrub_user(db: AsyncSession, user: User) -> None:
    """Apply the withdrawal to `user` inside the caller's transaction (no commit)."""
    now = utcnow()
    await db.execute(
        update(Session)
        .where(Session.user_id == user.id, Session.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    await db.execute(delete(StampCard).where(StampCard.user_id == user.id))
    await db.execute(delete(Coupon).where(Coupon.user_id == user.id))
    await db.execute(delete(StoreMember).where(StoreMember.user_id == user.id))
    user.kakao_id = tombstone_kakao_id()
    user.nickname = None
    user.deleted_at = user.deleted_at or now


async def withdraw_user(db: AsyncSession, user: User) -> str | None:
    """Withdraw `user` and commit. Returns the original Kakao id (for the unlink call), or
    None if the user was already withdrawn (idempotent)."""
    # Lock the row (MySQL) so a concurrent login/withdraw sees a consistent state.
    locked = await db.scalar(select(User).where(User.id == user.id).with_for_update())
    if locked is None or is_tombstone(locked.kakao_id):
        return None
    original = locked.kakao_id
    await scrub_user(db, locked)
    await db.commit()
    logger.info("user withdrawn: user_id=%s kakao_ref=%s", locked.id, kakao_ref(original))
    return original


async def withdraw_by_kakao_id(db: AsyncSession, kakao_id: str) -> bool:
    """Withdraw the user currently holding `kakao_id`. Unknown ids are a no-op."""
    if not kakao_id or is_tombstone(kakao_id):
        return False
    user = await db.scalar(select(User).where(User.kakao_id == kakao_id))
    if user is None:
        return False
    return await withdraw_user(db, user) is not None
