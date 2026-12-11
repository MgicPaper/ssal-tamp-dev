from datetime import datetime

from sqlalchemy import CHAR, CheckConstraint, ForeignKey, String, Text, true
from sqlalchemy.orm import Mapped, mapped_column

from ssal_tamp.models.base import (
    HASH_LEN,
    PUBLIC_ID_LEN,
    Base,
    BigIntPK,
    new_public_id,
    utcnow,
)

ROLE_OWNER = "owner"
ROLE_STAFF = "staff"

# Limits for what operators and owners may set (the SPA draws at most 50 stamps).
STORE_NAME_MAX = 100
STAMP_GOAL_MAX = 50
COOLDOWN_SEC_MAX = 7 * 24 * 60 * 60


class Store(Base):
    __tablename__ = "stores"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    public_id: Mapped[str] = mapped_column(
        String(PUBLIC_ID_LEN), unique=True, default=new_public_id
    )
    name: Mapped[str] = mapped_column(String(STORE_NAME_MAX))
    stamp_goal: Mapped[int] = mapped_column(default=10)
    reward_text: Mapped[str] = mapped_column(String(255), default="")
    cooldown_sec: Mapped[int] = mapped_column(default=600)
    # Owner's switch: False refuses every manual issuance (device key and /admin).
    manual_issue_enabled: Mapped[bool] = mapped_column(default=True, server_default=true())
    is_promoted: Mapped[bool] = mapped_column(default=False, index=True)
    promo_text: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class StoreKey(Base):
    __tablename__ = "store_keys"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    store_id: Mapped[int] = mapped_column(BigIntPK, ForeignKey("stores.id"), index=True)
    key_hash: Mapped[str] = mapped_column(CHAR(HASH_LEN), unique=True)
    label: Mapped[str | None] = mapped_column(String(100))
    revoked_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    # Refreshed on successful key auth, at most once a minute (services/store_keys.py).
    last_used_at: Mapped[datetime | None]


class StoreMember(Base):
    __tablename__ = "store_members"
    __table_args__ = (CheckConstraint("role IN ('owner', 'staff')", name="role"),)

    user_id: Mapped[str] = mapped_column(
        String(PUBLIC_ID_LEN), ForeignKey("users.id"), primary_key=True, autoincrement=False
    )
    store_id: Mapped[int] = mapped_column(
        BigIntPK, ForeignKey("stores.id"), primary_key=True, autoincrement=False, index=True
    )
    role: Mapped[str] = mapped_column(String(8))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
