"""Who claimed a QR, as the store owner may see it (ARCHITECTURE.md 3-1).

Owners never get a user id or nickname, only a code that is stable within one store and
differs between stores, so two owners cannot match up their customers. The warning counts by
user id, so it stays correct even if two customers ever shared a code.
"""

import base64
import hashlib
import hmac
from bisect import bisect_right
from collections import defaultdict
from collections.abc import Sequence
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ssal_tamp.core.config import Settings
from ssal_tamp.core.security import derive_key
from ssal_tamp.models import QrToken, Store
from ssal_tamp.models.qr_token import QR_STATE_MANUAL

_KEY_CONTEXT = b"ssal-tamp/customer-code/v1"
CODE_LEN = 6  # 30 bits: about 0.05% chance of any collision among 1,000 customers
# RFC 4648 base32 is A-Z2-7; swap the letters that read like digits (I, O) for 8 and 9.
_READABLE = str.maketrans("IO", "89")

REPEAT_WINDOW = timedelta(days=7)
REPEAT_WARN_AT = 3


def customer_code(settings: Settings, store: Store, user_id: str) -> str:
    """Keyed by SESSION_SECRET: rotating that secret changes every code."""
    key = derive_key(settings.session_secret.get_secret_value(), _KEY_CONTEXT)
    digest = hmac.new(key, f"{store.public_id}:{user_id}".encode(), hashlib.sha256).digest()
    return base64.b32encode(digest).decode("ascii")[:CODE_LEN].translate(_READABLE)


async def manual_claim_counts(
    db: AsyncSession, store: Store, tokens: Sequence[QrToken]
) -> dict[str, int]:
    """For each claimed token (by id): how many manual QRs the same customer claimed at
    `store` in the 7 days up to and including that claim.

    Relative to the claim, not to now, so a warning does not fade from old records."""
    claimed = [t for t in tokens if t.used_at is not None and t.used_by is not None]
    if not claimed:
        return {}
    rows = await db.execute(
        select(QrToken.used_by, QrToken.used_at)
        .where(
            QrToken.store_id == store.id,
            QrToken.state == QR_STATE_MANUAL,
            QrToken.used_by.in_({t.used_by for t in claimed}),
            QrToken.used_at > min(t.used_at for t in claimed) - REPEAT_WINDOW,
            QrToken.used_at <= max(t.used_at for t in claimed),
        )
        .order_by(QrToken.used_at)
    )
    times: dict[str, list[datetime]] = defaultdict(list)
    for user_id, used_at in rows:
        times[user_id].append(used_at)
    return {
        t.id: bisect_right(times[t.used_by], t.used_at)
        - bisect_right(times[t.used_by], t.used_at - REPEAT_WINDOW)
        for t in claimed
    }
