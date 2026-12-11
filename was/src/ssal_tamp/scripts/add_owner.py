"""Operator only: register a store owner (there is no self sign-up).

The owner logs in with Kakao once and reads their id from GET /api/auth/me.

Usage (from was/):
    uv run python -m ssal_tamp.scripts.add_owner --store <store public id> --user <user id>
    uv run python -m ssal_tamp.scripts.add_owner --create-store "<name>" --goal 10 --user <user id>
    uv run python -m ssal_tamp.scripts.add_owner --create-store "<name>" --cooldown 30 --user <id>

Idempotent. With --create-store, a store of that name which the user already owns is
reused (and left unchanged) instead of creating a second one. Everything after that
(name, goal, cooldown, handing the store over) is done by the owner in /admin.
A new store has no key; the owner creates one there too.
"""

import argparse
import asyncio
import sys

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ssal_tamp.core.config import get_settings
from ssal_tamp.core.db import make_engine, make_sessionmaker
from ssal_tamp.models import Store, StoreMember
from ssal_tamp.models.store import (
    COOLDOWN_SEC_MAX,
    ROLE_OWNER,
    STAMP_GOAL_MAX,
    STORE_NAME_MAX,
)
from ssal_tamp.services.members import attach_owner, require_active_user

DEFAULT_GOAL = 10

_OUTCOMES = {
    "added": "Added user {user} as owner of {store}",
    "promoted": "Promoted user {user} from staff to owner of {store}",
    "unchanged": "No change: user {user} already owns {store}",
}


def _describe(store: Store) -> str:
    return (
        f"store {store.name!r} (public_id={store.public_id}, goal={store.stamp_goal}, "
        f"cooldown={store.cooldown_sec}s)"
    )


async def add_owner(
    sessionmaker: async_sessionmaker[AsyncSession], *, store_public_id: str, user_id: str
) -> str:
    """Attach an owner to an existing store. Returns what was done; LookupError for an
    unknown store or an unknown / withdrawn user."""
    async with sessionmaker() as db, db.begin():
        store = await db.scalar(select(Store).where(Store.public_id == store_public_id))
        if store is None:
            raise LookupError(f"no store with public_id {store_public_id!r}")
        outcome = await attach_owner(db, store.id, user_id)
        return _OUTCOMES[outcome].format(user=user_id, store=_describe(store))


async def create_owned_store(
    sessionmaker: async_sessionmaker[AsyncSession],
    *,
    name: str,
    goal: int,
    user_id: str,
    cooldown: int | None = None,
) -> str:
    """`cooldown` (seconds between stamps by one customer) defaults to the model's 600."""
    async with sessionmaker() as db, db.begin():
        await require_active_user(db, user_id)
        existing = await db.scalar(
            select(Store)
            .join(StoreMember, StoreMember.store_id == Store.id)
            .where(
                Store.name == name,
                StoreMember.user_id == user_id,
                StoreMember.role == ROLE_OWNER,
            )
            .order_by(Store.id)
            .limit(1)
        )
        if existing is not None:
            return _OUTCOMES["unchanged"].format(user=user_id, store=_describe(existing))
        store = Store(name=name, stamp_goal=goal)
        if cooldown is not None:
            store.cooldown_sec = cooldown
        db.add(store)
        await db.flush()
        await attach_owner(db, store.id, user_id)
        return f"Created {_describe(store)} with owner {user_id}"


async def _main(args: argparse.Namespace) -> str:
    engine = make_engine(get_settings().database_url)
    try:
        sessionmaker = make_sessionmaker(engine)
        if args.store is not None:
            return await add_owner(sessionmaker, store_public_id=args.store, user_id=args.user)
        return await create_owned_store(
            sessionmaker,
            name=args.create_store,
            goal=args.goal,
            user_id=args.user,
            cooldown=args.cooldown,
        )
    finally:
        await engine.dispose()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--store", help="public_id of an existing store")
    target.add_argument("--create-store", metavar="NAME", help="create a store with this name")
    parser.add_argument("--goal", type=int, help="with --create-store: stamps per coupon (10)")
    parser.add_argument(
        "--cooldown",
        type=int,
        metavar="SECONDS",
        help="with --create-store: seconds before the same customer can stamp again (600)",
    )
    parser.add_argument("--user", required=True, help="the owner's id from GET /api/auth/me")
    args = parser.parse_args(argv)
    if args.store is not None and args.goal is not None:
        parser.error("--goal only applies to --create-store")
    if args.store is not None and args.cooldown is not None:
        parser.error("--cooldown only applies to --create-store")
    if args.cooldown is not None and not 0 <= args.cooldown <= COOLDOWN_SEC_MAX:
        parser.error(f"--cooldown must be 0..{COOLDOWN_SEC_MAX}")
    if args.create_store is not None:
        args.create_store = args.create_store.strip()
        if not 1 <= len(args.create_store) <= STORE_NAME_MAX:
            parser.error(f"--create-store name must be 1..{STORE_NAME_MAX} characters")
        args.goal = DEFAULT_GOAL if args.goal is None else args.goal
        if not 1 <= args.goal <= STAMP_GOAL_MAX:
            parser.error(f"--goal must be 1..{STAMP_GOAL_MAX}")
    try:
        print(asyncio.run(_main(args)))
    except LookupError as exc:
        sys.exit(f"error: {exc}")


if __name__ == "__main__":
    main()
