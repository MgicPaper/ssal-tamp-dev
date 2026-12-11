"""Store membership. A store's first owner is registered by an operator script (no self
sign-up); after that an owner can hand the store over."""

import logging

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from ssal_tamp.core.errors import AppError, ErrorCode
from ssal_tamp.models import Store, StoreMember, User
from ssal_tamp.models.store import ROLE_OWNER

logger = logging.getLogger(__name__)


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


async def transfer_ownership(
    db: AsyncSession, store_id: int, from_user_id: str, to_user_id: str
) -> None:
    """Replace `from_user_id` by `to_user_id` as an owner of the store. Commits. Other owners
    and the device keys are untouched."""
    if from_user_id == to_user_id:
        raise AppError(ErrorCode.VALIDATION_ERROR, 422, "Invalid request: body.new_owner_id")
    # End the read snapshot opened while authorizing, so the checks below see current rows.
    await db.commit()
    # Same lock withdrawal takes first: the new owner cannot be withdrawn halfway through.
    target = await db.scalar(
        select(User).where(User.id == to_user_id, User.deleted_at.is_(None)).with_for_update()
    )
    if target is None:
        await db.rollback()
        raise AppError.user_not_found()
    # One transfer per store at a time: two co-owners handing over to each other would
    # otherwise both see the other as still owner, and leave the store with nobody.
    await db.execute(select(Store.id).where(Store.id == store_id).with_for_update())
    # Only a request that really gives up an ownership may hand one out (the caller may
    # have lost it since authorization, e.g. to a double click).
    removed = await db.execute(
        delete(StoreMember).where(
            StoreMember.store_id == store_id,
            StoreMember.user_id == from_user_id,
            StoreMember.role == ROLE_OWNER,
        )
    )
    if removed.rowcount != 1:
        await db.rollback()
        raise AppError(ErrorCode.NOT_FOUND, 404, "Not Found")
    await attach_owner(db, store_id, to_user_id)
    await db.commit()
    # WARNING so that it reaches the server log: the only trace of who gave the store away.
    logger.warning(
        "store ownership transferred: store_id=%s from=%s to=%s", store_id, from_user_id, to_user_id
    )
