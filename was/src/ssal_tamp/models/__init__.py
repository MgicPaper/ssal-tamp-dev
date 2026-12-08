"""SQLAlchemy models. Importing this package registers every table on Base.metadata."""

from ssal_tamp.models.base import Base
from ssal_tamp.models.coupon import Coupon
from ssal_tamp.models.qr_token import QrToken
from ssal_tamp.models.session import Session
from ssal_tamp.models.stamp import StampCard, StampLog
from ssal_tamp.models.store import Store, StoreKey, StoreMember
from ssal_tamp.models.user import User

__all__ = [
    "Base",
    "Coupon",
    "QrToken",
    "Session",
    "StampCard",
    "StampLog",
    "Store",
    "StoreKey",
    "StoreMember",
    "User",
]
