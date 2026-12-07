from datetime import datetime

from sqlalchemy import CHAR, ForeignKey, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from ssal_tamp.models.base import HASH_LEN, PUBLIC_ID_LEN, Base, BigIntPK, new_public_id, utcnow

QR_TYPE_ACCUMULATE = "accumulate"


class QrToken(Base):
    __tablename__ = "qr_tokens"
    __table_args__ = (
        # Periodic cleanup of expired tokens; store-side hourly issuance limits.
        Index("ix_qr_tokens_store_id_created_at", "store_id", "created_at"),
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
