from datetime import datetime

from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column

from ssal_tamp.models.base import PUBLIC_ID_LEN, Base, new_public_id, utcnow


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(PUBLIC_ID_LEN), primary_key=True, default=new_public_id)
    # Kakao user IDs are 64-bit integers; stored as string to stay provider-agnostic.
    kakao_id: Mapped[str] = mapped_column(String(64), unique=True)
    nickname: Mapped[str | None] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    deleted_at: Mapped[datetime | None]
