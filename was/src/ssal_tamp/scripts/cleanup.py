"""Maintenance: purge stale QR tokens and dead login sessions.

Usage (from was/):
    uv run python -m ssal_tamp.scripts.cleanup [--days 7] [--token-days 90] [--dry-run]

Deletes, in batches of 1000 rows per transaction:
  * qr_tokens that were NEVER used and expired more than --token-days ago. They are the
    issuance audit log, so the default matches the longest stats window (90 days).
    Used tokens are kept: stamp_logs.qr_token_id references them (the ledger), and the
    guard below also skips any unused token a stamp_log happens to reference.
  * sessions that expired, or were revoked, more than --days ago.
Nothing is updated or nulled; only those rows are removed. Safe to run concurrently with
the app (claims only touch unexpired tokens; the session lookup ignores dead sessions)
and idempotent, so scheduling it daily (cron / systemd timer / k8s CronJob) is enough.
Scheduling belongs to deploy/.
Exit code 0 on success; prints the number of deleted (or, with --dry-run, matching) rows.
"""

import argparse
import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import Select, delete, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ssal_tamp.core.config import get_settings
from ssal_tamp.core.db import make_engine, make_sessionmaker
from ssal_tamp.models import QrToken, Session, StampLog
from ssal_tamp.models.base import utcnow

DEFAULT_DAYS = 7
DEFAULT_TOKEN_DAYS = 90
BATCH_SIZE = 1000


@dataclass(frozen=True)
class CleanupResult:
    qr_tokens: int
    sessions: int


def _stale_tokens(cutoff: datetime) -> Select:
    return select(QrToken.id).where(
        QrToken.used_at.is_(None),
        QrToken.expires_at < cutoff,
        ~exists().where(StampLog.qr_token_id == QrToken.id),
    )


def _dead_sessions(cutoff: datetime) -> Select:
    return select(Session.id).where(or_(Session.expires_at < cutoff, Session.revoked_at < cutoff))


async def _purge(
    sessionmaker: async_sessionmaker[AsyncSession], ids_query: Select, model, dry_run: bool
) -> int:
    if dry_run:
        async with sessionmaker() as s:
            return await s.scalar(select(func.count()).select_from(ids_query.subquery())) or 0
    total = 0
    while True:
        # Select ids first: MySQL rejects LIMIT inside an IN (subquery) of a DELETE.
        async with sessionmaker() as s, s.begin():
            ids = (await s.scalars(ids_query.limit(BATCH_SIZE))).all()
            if not ids:
                return total
            await s.execute(delete(model).where(model.id.in_(ids)))
        total += len(ids)


async def cleanup(
    sessionmaker: async_sessionmaker[AsyncSession],
    *,
    days: int = DEFAULT_DAYS,
    token_days: int = DEFAULT_TOKEN_DAYS,
    now: datetime | None = None,
    dry_run: bool = False,
) -> CleanupResult:
    if days < 0 or token_days < 0:
        raise ValueError("days must be >= 0")
    now = now or utcnow()
    token_cutoff = now - timedelta(days=token_days)
    session_cutoff = now - timedelta(days=days)
    return CleanupResult(
        qr_tokens=await _purge(sessionmaker, _stale_tokens(token_cutoff), QrToken, dry_run),
        sessions=await _purge(sessionmaker, _dead_sessions(session_cutoff), Session, dry_run),
    )


async def _main(days: int, token_days: int, dry_run: bool) -> CleanupResult:
    engine = make_engine(get_settings().database_url)
    try:
        return await cleanup(
            make_sessionmaker(engine), days=days, token_days=token_days, dry_run=dry_run
        )
    finally:
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--days", type=int, default=DEFAULT_DAYS, help="session grace period")
    parser.add_argument(
        "--token-days",
        type=int,
        default=DEFAULT_TOKEN_DAYS,
        help="how long unused QR tokens stay in the issuance log",
    )
    parser.add_argument("--dry-run", action="store_true", help="count only, delete nothing")
    args = parser.parse_args()
    if args.days < 0 or args.token_days < 0:
        parser.error("--days and --token-days must be >= 0")
    result = asyncio.run(_main(args.days, args.token_days, args.dry_run))
    verb = "would delete" if args.dry_run else "deleted"
    print(f"{verb}: qr_tokens={result.qr_tokens} sessions={result.sessions}")


if __name__ == "__main__":
    main()
