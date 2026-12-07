from datetime import datetime

from sqlalchemy import ForeignKey, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from ssal_tamp.models.base import PUBLIC_ID_LEN, Base, BigIntPK, utcnow


class StampCard(Base):
    """Read cache of the per-(user, store) stamp count. `stamp_logs` is the ledger."""

    __tablename__ = "stamp_cards"

    user_id: Mapped[str] = mapped_column(
        String(PUBLIC_ID_LEN), ForeignKey("users.id"), primary_key=True, autoincrement=False
    )
    store_id: Mapped[int] = mapped_column(
        BigIntPK, ForeignKey("stores.id"), primary_key=True, autoincrement=False
    )
    count: Mapped[int] = mapped_column(default=0)
    # Time of the last stamp; read under the row lock (SELECT ... FOR UPDATE) for cooldown.
    last_stamped_at: Mapped[datetime | None]
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)


class StampLog(Base):
    __tablename__ = "stamp_logs"
    __table_args__ = (
        # Cooldown check: latest log for (user, store).
        Index("ix_stamp_logs_user_id_store_id_created_at", "user_id", "store_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(String(PUBLIC_ID_LEN), ForeignKey("users.id"))
    store_id: Mapped[int] = mapped_column(BigIntPK, ForeignKey("stores.id"), index=True)
    # UNIQUE: second line of defence against double-claiming one QR token.
    qr_token_id: Mapped[str] = mapped_column(
        String(PUBLIC_ID_LEN), ForeignKey("qr_tokens.id"), unique=True
    )
    delta: Mapped[int] = mapped_column(default=1)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
