"""StampPolicyService: claim a QR token (atomic consume + cooldown + goal -> coupon).

Concurrency design (see also the commit message / task report):

* The token is consumed with ONE conditional UPDATE
  (`WHERE token_hash=? AND used_at IS NULL AND expires_at > now`); rowcount == 1 means
  this transaction won. On MySQL/InnoDB the UPDATE takes an X lock on the token row, so
  a concurrent claim blocks until we commit and then re-evaluates the WHERE against the
  committed row (UPDATE is a "current read"), matching 0 rows.
* `stamp_logs.qr_token_id` is UNIQUE: even if the UPDATE guard were bypassed, a second
  ledger row for the same token fails with IntegrityError -> TOKEN_USED.
* Cooldown is checked BEFORE consuming, under a row lock on the (user, store) stamp card:
  the card is created if missing (insert-or-ignore), then read with SELECT ... FOR UPDATE.
  Locking reads see the latest committed row regardless of the REPEATABLE READ snapshot,
  so two claims by the same user at the same store serialize and the second sees the
  first's `last_stamped_at`.
* Withdrawal: every claim first takes a shared lock on its user row and re-checks
  `deleted_at` (see `_lock_active_user`), so a claim in flight cannot write a card or
  coupon for a user that withdrawal (X lock on the same row) has scrubbed.
* Lock order is always user -> card -> token (each retry repeats it from scratch), so
  claims cannot deadlock on each other's rows, and withdrawal (user -> cards/coupons)
  queues behind / ahead of a claim on the user row before touching anything else.
* Idempotency: a re-claim by the user who already consumed the token returns the current
  card state (coupon_issued=False) instead of TOKEN_USED / COOLDOWN.
"""

import asyncio
import logging
import math
import random
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.dialects import mysql, sqlite
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ssal_tamp.core.errors import AppError, ErrorCode
from ssal_tamp.core.security import hash_token
from ssal_tamp.models import Coupon, QrToken, StampCard, StampLog, Store, User
from ssal_tamp.models.base import utcnow
from ssal_tamp.models.coupon import COUPON_ACTIVE, COUPON_EXPIRED
from ssal_tamp.services import qr_tokens
from ssal_tamp.services.qr_tokens import is_well_formed, token_state

logger = logging.getLogger(__name__)

_ERRORS = {
    ErrorCode.TOKEN_USED: AppError.token_used,
    ErrorCode.TOKEN_EXPIRED: AppError.token_expired,
}


@dataclass(frozen=True)
class ClaimResult:
    store_public_id: str
    store_name: str
    count: int
    goal: int
    coupon_issued: bool


def _state_error(code: str) -> AppError:
    return _ERRORS[code]()


async def _lock_active_user(db: AsyncSession, user_id: str) -> None:
    """Take a lock on the user row (first lock of every claim) and raise UNAUTHORIZED if
    the user was withdrawn (or vanished) since authentication.

    MySQL: `SELECT ... LOCK IN SHARE MODE` (S lock). Concurrent claims by the same user
    share it; withdrawal's `SELECT ... FOR UPDATE` (X) waits for them, and they wait for
    it. A claim never upgrades it to X (claims never update `users`; the stamp_cards /
    coupons FK checks take S locks on the same row), so no S->X upgrade deadlock.
    It is a locking read, so `deleted_at` is the latest committed value even under
    REPEATABLE READ. SQLite (tests/dev) ignores FOR SHARE, so take its database write
    lock with a no-op UPDATE instead; withdrawal then serializes the same way.
    """
    if db.get_bind().dialect.name == "sqlite":
        await db.execute(update(User).where(User.id == user_id).values(id=User.id))
        stmt = select(User.id, User.deleted_at).where(User.id == user_id)
    else:
        stmt = select(User.id, User.deleted_at).where(User.id == user_id).with_for_update(read=True)
    row = (await db.execute(stmt)).first()
    if row is None or row.deleted_at is not None:
        raise AppError.unauthorized()


async def _lock_card(db: AsyncSession, user_id: str, store_id: int) -> StampCard:
    """Insert the card if missing (concurrency-safe), then lock and return it."""
    values = {"user_id": user_id, "store_id": store_id, "count": 0, "updated_at": utcnow()}
    dialect = db.get_bind().dialect.name
    if dialect == "mysql":
        stmt = mysql.insert(StampCard).values(**values)
        # No-op update: just takes the row lock if it already exists.
        stmt = stmt.on_duplicate_key_update(user_id=stmt.inserted.user_id)
    elif dialect == "sqlite":
        stmt = sqlite.insert(StampCard).values(**values).on_conflict_do_nothing()
    else:  # pragma: no cover - only MySQL (prod) and SQLite (tests) are supported
        raise RuntimeError(f"unsupported dialect {dialect}")
    await db.execute(stmt)
    card = await db.scalar(
        select(StampCard)
        .where(StampCard.user_id == user_id, StampCard.store_id == store_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    assert card is not None  # noqa: S101 - just upserted inside this transaction
    return card


def _cooldown_remaining(card: StampCard, store: Store, now: datetime) -> float:
    if card.last_stamped_at is None or store.cooldown_sec <= 0:
        return 0.0
    ends = card.last_stamped_at + timedelta(seconds=store.cooldown_sec)
    return max(0.0, (ends - now).total_seconds())


async def _locked_token(db: AsyncSession, token_hash: str) -> QrToken | None:
    """Locking read: returns the latest committed row even under MySQL REPEATABLE READ
    (a plain SELECT would reuse the snapshot taken by the pre-check)."""
    return await db.scalar(
        select(QrToken)
        .where(QrToken.token_hash == token_hash)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


async def _consume(db: AsyncSession, token_hash: str, user_id: str, now: datetime) -> bool:
    """Atomically mark the token used by `user_id`. Returns True if this call consumed it,
    False if `user_id` had already consumed it (idempotent retry). Otherwise raises the
    precise token error."""
    result = await db.execute(
        update(QrToken)
        .where(
            QrToken.token_hash == token_hash,
            QrToken.used_at.is_(None),
            QrToken.expires_at > now,
        )
        .values(used_at=now, used_by=user_id)
        .execution_options(synchronize_session=False)
    )
    if result.rowcount == 1:
        return True
    row = await _locked_token(db, token_hash)
    if row is None:
        raise AppError.token_invalid()
    if row.used_at is not None and row.used_by == user_id:
        return False
    # If the row still looks claimable here, someone else holds it: report it as used.
    raise _state_error(token_state(row, now) or ErrorCode.TOKEN_USED)


# MySQL "Deadlock found" / "Lock wait timeout exceeded": the transaction (or statement)
# was rolled back by InnoDB and is safe to retry from scratch.
RETRYABLE_MYSQL_ERRORS = frozenset({1213, 1205})
CLAIM_MAX_ATTEMPTS = 3
_sleep = asyncio.sleep  # indirection so tests can skip the real backoff


def is_retryable_lock_error(exc: DBAPIError) -> bool:
    args = getattr(exc.orig, "args", ())
    return bool(args) and args[0] in RETRYABLE_MYSQL_ERRORS


async def claim(db: AsyncSession, user: User, token: str) -> ClaimResult:
    """Consume `token` for `user` and add a stamp. Commits on success, rolls back otherwise.

    Re-claiming a token this same user already consumed (e.g. a retry after a lost
    response) returns the current card state with coupon_issued=False and stamps nothing.

    A MySQL deadlock / lock-wait timeout (1213/1205) is retried, up to CLAIM_MAX_ATTEMPTS
    attempts in total, each in a fresh transaction after a short jittered backoff (e.g.
    several concurrent first-ever stamps by one user at one store racing on the card
    insert). Every attempt re-runs all checks, so a retry cannot double-stamp; any other
    error, or the last lock error, surfaces unchanged.
    """
    user_id = user.id  # rollback expires ORM objects; never touch `user` after one
    for attempt in range(1, CLAIM_MAX_ATTEMPTS + 1):
        try:
            return await _claim(db, user_id, token)
        except DBAPIError as exc:
            await db.rollback()
            if attempt < CLAIM_MAX_ATTEMPTS and is_retryable_lock_error(exc):
                logger.warning(
                    "claim hit MySQL lock error %s (attempt %d/%d); retrying",
                    exc.orig.args[0],
                    attempt,
                    CLAIM_MAX_ATTEMPTS,
                )
                await _sleep(_backoff(attempt))
                continue
            raise
        except Exception:
            await db.rollback()
            raise
    raise AssertionError("unreachable")  # pragma: no cover


def _backoff(attempt: int) -> float:
    """Jittered backoff so colliding claims don't retry in lockstep: ~10-50 ms, then
    ~20-100 ms. Not used for security, so `random` is fine."""
    return random.uniform(0.01, 0.05) * attempt  # noqa: S311


async def _replay(db: AsyncSession, store: Store, card: StampCard | None) -> ClaimResult:
    """Idempotent answer for a token the caller already consumed. Writes nothing."""
    result = ClaimResult(
        store_public_id=store.public_id,
        store_name=store.name,
        count=card.count if card is not None else 0,
        goal=store.stamp_goal,
        coupon_issued=False,
    )
    await db.rollback()  # drop locks / a card row inserted by _lock_card
    return result


async def _claim(db: AsyncSession, user_id: str, token: str) -> ClaimResult:
    if not is_well_formed(token):
        raise AppError.token_invalid()
    token_hash = hash_token(token)
    now = utcnow()

    # 1) Cheap non-locking pre-check: gives the store (needed for cooldown), no writes.
    found = await qr_tokens.load_by_hash(db, token_hash)
    if found is None:
        raise AppError.token_invalid()
    qr, store = found

    # 2) Lock the user row and re-check it is not withdrawn. Withdrawal holds an X lock on
    #    this row while deleting cards/coupons, so after this point it cannot interleave
    #    with our card/coupon writes; if it committed before, we stop here with nothing
    #    written and the token untouched.
    await _lock_active_user(db, user_id)
    if qr.used_at is not None and qr.used_by == user_id:
        card = await db.get(StampCard, (user_id, store.id))
        return await _replay(db, store, card)
    if (code := token_state(qr, now)) is not None:
        raise _state_error(code)

    # 3) Lock the (user, store) card, re-read the token with a locking read (a concurrent
    #    claim may have committed meanwhile), then check cooldown BEFORE consuming.
    card = await _lock_card(db, user_id, store.id)
    latest = await _locked_token(db, token_hash)
    if latest is None:  # pragma: no cover - tokens are never deleted while claimable
        raise AppError.token_invalid()
    if latest.used_at is not None and latest.used_by == user_id:
        return await _replay(db, store, card)
    if (code := token_state(latest, now)) is not None:
        raise _state_error(code)
    remaining = _cooldown_remaining(card, store, now)
    if remaining > 0:
        err = AppError.cooldown()
        err.headers = {"Retry-After": str(max(1, math.ceil(remaining)))}
        raise err  # rollback (in claim) also removes a card row inserted just now

    # 4) Atomic consume: the single conditional UPDATE is the authoritative guard.
    if not await _consume(db, token_hash, user_id, now):
        return await _replay(db, store, card)

    # 5) Ledger row; the UNIQUE qr_token_id is the last line of defence.
    delta = qr.count
    db.add(
        StampLog(user_id=user_id, store_id=store.id, qr_token_id=qr.id, delta=delta, created_at=now)
    )
    try:
        await db.flush()
    except IntegrityError:
        raise AppError.token_used() from None

    # 6) Card +delta; goal reached -> one coupon and reset by `goal`.
    goal = store.stamp_goal
    card.count += delta
    card.last_stamped_at = now
    coupon_issued = False
    if goal > 0 and card.count >= goal:
        db.add(Coupon(user_id=user_id, store_id=store.id, issued_at=now))
        card.count -= goal
        coupon_issued = True

    await db.commit()
    return ClaimResult(
        store_public_id=store.public_id,
        store_name=store.name,
        count=card.count,
        goal=goal,
        coupon_issued=coupon_issued,
    )


def coupon_status(coupon: Coupon, now: datetime) -> str:
    """Active coupons past `expires_at` read as expired (computed; no batch job)."""
    if coupon.status == COUPON_ACTIVE and coupon.expires_at is not None and coupon.expires_at < now:
        return COUPON_EXPIRED
    return coupon.status
