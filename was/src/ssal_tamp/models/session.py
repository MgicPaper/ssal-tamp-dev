from datetime import datetime

from sqlalchemy import CHAR, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from ssal_tamp.models.base import HASH_LEN, PUBLIC_ID_LEN, Base, BigIntPK, utcnow


class Session(Base):
    """Server-side login session. The cookie holds a random token; only its hash is stored."""

    __tablename__ = "sessions"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(String(PUBLIC_ID_LEN), ForeignKey("users.id"), index=True)
    token_hash: Mapped[str] = mapped_column(CHAR(HASH_LEN), unique=True)
    expires_at: Mapped[datetime] = mapped_column(index=True)
    revoked_at: Mapped[datetime | None]
    # Not in ARCHITECTURE.md section 4; needed for auditing / sliding expiry.
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
