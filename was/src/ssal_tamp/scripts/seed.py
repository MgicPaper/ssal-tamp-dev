"""Dev seed: create one demo store and print a freshly generated store key ONCE.

Usage (from was/, after `uv run alembic upgrade head`):
    uv run python -m ssal_tamp.scripts.seed [--name "데모 카페"] [--goal 10] [--cooldown-sec 600]
        [--owner <user id from GET /api/auth/me>]

The store is promoted (shows up in /api/public/promotions). For a live demo use a small
goal and cooldown, e.g. `--goal 3 --cooldown-sec 0`, to reach a coupon quickly.

Only the SHA-256 of the key is stored. If the key is lost, run the script again
to create another key for a new store (or revoke and re-issue in a later task).
"""

import argparse
import asyncio
import sys

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ssal_tamp.core.config import get_settings
from ssal_tamp.core.db import make_engine, make_sessionmaker
from ssal_tamp.models import Store
from ssal_tamp.services.members import attach_owner
from ssal_tamp.services.store_keys import new_store_key


async def seed_demo_store(
    sessionmaker: async_sessionmaker[AsyncSession],
    name: str,
    *,
    goal: int = 10,
    cooldown_sec: int = 600,
    owner_user_id: str | None = None,
) -> tuple[Store, str]:
    """Create a promoted demo store + one store key (and optionally its owner). Returns
    (store, plaintext_key). An unknown owner raises LookupError and creates nothing."""
    async with sessionmaker() as session, session.begin():
        store = Store(
            name=name,
            stamp_goal=goal,
            reward_text="아메리카노 1잔 무료",
            cooldown_sec=cooldown_sec,
            is_promoted=True,
            promo_text="오픈 기념 스탬프 2배 이벤트",
        )
        session.add(store)
        await session.flush()
        key, plaintext_key = new_store_key(store.id, "seed")
        session.add(key)
        if owner_user_id is not None:
            await attach_owner(session, store.id, owner_user_id)
    return store, plaintext_key


async def _main(name: str, goal: int, cooldown_sec: int, owner: str | None) -> None:
    engine = make_engine(get_settings().database_url)
    try:
        store, key = await seed_demo_store(
            make_sessionmaker(engine),
            name,
            goal=goal,
            cooldown_sec=cooldown_sec,
            owner_user_id=owner,
        )
    finally:
        await engine.dispose()
    print(
        f"Created store {store.name!r} public_id={store.public_id} "
        f"goal={store.stamp_goal} cooldown_sec={store.cooldown_sec} promoted={store.is_promoted}"
    )
    if owner:
        print(f"Owner: {owner}")
    print("Store key (shown once, only its hash is stored):")
    print(key)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--name", default="데모 카페")
    parser.add_argument("--goal", type=int, default=10, help="stamps needed for a coupon")
    parser.add_argument("--cooldown-sec", type=int, default=600, help="per-user re-stamp wait")
    parser.add_argument("--owner", help="user id to register as the demo store's owner")
    args = parser.parse_args()
    if args.goal < 1 or args.cooldown_sec < 0:
        parser.error("--goal must be >= 1 and --cooldown-sec >= 0")
    try:
        asyncio.run(_main(args.name, args.goal, args.cooldown_sec, args.owner))
    except LookupError as exc:
        sys.exit(f"error: {exc}")


if __name__ == "__main__":
    main()
