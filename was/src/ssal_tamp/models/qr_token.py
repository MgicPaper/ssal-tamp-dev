from datetime import datetime

from sqlalchemy import (
    CHAR,
    CheckConstraint,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
    event,
)
from sqlalchemy.orm import Mapped, mapped_column

from ssal_tamp.models.base import HASH_LEN, PUBLIC_ID_LEN, Base, BigIntPK, new_public_id, utcnow

QR_TYPE_ACCUMULATE = "accumulate"

QR_STATE_AUTO = "auto"
QR_STATE_MANUAL = "manual"
REASON_MAX_LEN = 200


class QrToken(Base):
    __tablename__ = "qr_tokens"
    __table_args__ = (
        # Periodic cleanup of expired tokens; store-side hourly issuance limits.
        Index("ix_qr_tokens_store_id_created_at", "store_id", "created_at"),
        # One token per order once the POS API sets it; NULLs never collide.
        UniqueConstraint("store_id", "order_ref"),
        CheckConstraint("state IN ('auto', 'manual')", name="state"),
        # "Exactly one" cannot be a DB constraint: rows from before the audit columns have
        # neither. The DB forbids both; `_require_one_issuer` covers new rows.
        CheckConstraint(
            "issued_by_key_id IS NULL OR issued_by_user_id IS NULL", name="single_issuer"
        ),
    )

    # Exposed to the store client for status polling (GET /api/store/qr-tokens/{id}).
    id: Mapped[str] = mapped_column(String(PUBLIC_ID_LEN), primary_key=True, default=new_public_id)
    token_hash: Mapped[str] = mapped_column(CHAR(HASH_LEN), unique=True)
    store_id: Mapped[int] = mapped_column(BigIntPK, ForeignKey("stores.id"))
    type: Mapped[str] = mapped_column(String(16), default=QR_TYPE_ACCUMULATE)
    count: Mapped[int] = mapped_column(default=1)
    expires_at: Mapped[datetime] = mapped_column(index=True)
    used_at: Mapped[datetime | None]
    used_by: Mapped[str | None] = mapped_column(
        String(PUBLIC_ID_LEN), ForeignKey("users.id"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    # Issuance audit (ARCHITECTURE.md 3-1). No default: every issuer states it.
    state: Mapped[str] = mapped_column(String(8))
    reason: Mapped[str | None] = mapped_column(String(REASON_MAX_LEN))
    issued_by_key_id: Mapped[int | None] = mapped_column(
        BigIntPK, ForeignKey("store_keys.id"), index=True
    )
    issued_by_user_id: Mapped[str | None] = mapped_column(
        String(PUBLIC_ID_LEN), ForeignKey("users.id"), index=True
    )
    order_ref: Mapped[str | None] = mapped_column(String(64))


@event.listens_for(QrToken, "before_insert")
def _require_one_issuer(_mapper, _connection, token: QrToken) -> None:
    """Every new token records exactly one issuer: a device key or a person."""
    if (token.issued_by_key_id is None) == (token.issued_by_user_id is None):
        raise ValueError("exactly one of issued_by_key_id / issued_by_user_id must be set")
