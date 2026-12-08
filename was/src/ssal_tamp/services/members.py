"""Store membership. Owners are registered by operator scripts only (no self sign-up)."""

from sqlalchemy.ext.asyncio import AsyncSession

from ssal_tamp.models import StoreMember, User
from ssal_tamp.models.store import ROLE_OWNER


async def require_active_user(db: AsyncSession, user_id: str) -> User:
    user = await db.get(User, user_id)
    if user is None or user.deleted_at is not None:
        raise LookupError(f"no active user with id {user_id!r}")
    return user


async def attach_owner(db: AsyncSession, store_id: int, user_id: str) -> str:
    """Make `user_id` an owner of the store inside the caller's transaction. Returns
    "added", "promoted" (was staff) or "unchanged"."""
    await require_active_user(db, user_id)
    member = await db.get(StoreMember, (user_id, store_id))
    if member is None:
        db.add(StoreMember(user_id=user_id, store_id=store_id, role=ROLE_OWNER))
        await db.flush()
        return "added"
    if member.role == ROLE_OWNER:
        return "unchanged"
    member.role = ROLE_OWNER
    await db.flush()
    return "promoted"
