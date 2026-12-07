from datetime import datetime

from sqlalchemy import ForeignKey, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from ssal_tamp.models.base import PUBLIC_ID_LEN, Base, BigIntPK, new_public_id, utcnow

COUPON_ACTIVE = "active"
COUPON_USED = "used"
COUPON_EXPIRED = "expired"


class Coupon(Base):
    __tablename__ = "coupons"
    __table_args__ = (Index("ix_coupons_user_id_status", "user_id", "status"),)

    id: Mapped[str] = mapped_column(String(PUBLIC_ID_LEN), primary_key=True, default=new_public_id)
    user_id: Mapped[str] = mapped_column(String(PUBLIC_ID_LEN), ForeignKey("users.id"))
    store_id: Mapped[int] = mapped_column(BigIntPK, ForeignKey("stores.id"), index=True)
    status: Mapped[str] = mapped_column(String(16), default=COUPON_ACTIVE)
    issued_at: Mapped[datetime] = mapped_column(default=utcnow)
    used_at: Mapped[datetime | None]
    # NULL = never expires. Reported as "expired" on read once passed (no batch job).
    expires_at: Mapped[datetime | None]
