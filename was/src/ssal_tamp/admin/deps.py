"""Owner authorization for /api/admin/stores/{public_id}/*."""

from dataclasses import dataclass

from fastapi import Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ssal_tamp.auth.deps import get_current_user
from ssal_tamp.core.db import get_session
from ssal_tamp.core.errors import AppError, ErrorCode
from ssal_tamp.models import Store, StoreMember, User
from ssal_tamp.models.store import ROLE_OWNER


def not_found() -> AppError:
    return AppError(ErrorCode.NOT_FOUND, 404, "Not Found")


@dataclass(frozen=True)
class OwnedStore:
    store: Store
    user: User


async def get_owned_store(
    public_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> OwnedStore:
    """An unknown store, a store the user is not a member of, and a staff membership all
    give the same 404, so store existence is not revealed."""
    store = await db.scalar(
        select(Store)
        .join(StoreMember, StoreMember.store_id == Store.id)
        .where(
            Store.public_id == public_id,
            StoreMember.user_id == user.id,
            StoreMember.role == ROLE_OWNER,
        )
    )
    if store is None:
        raise not_found()
    return OwnedStore(store=store, user=user)
