"""Dev seed: create one demo store and print a freshly generated store key ONCE.

Usage (from was/, after `uv run alembic upgrade head`):
    uv run python -m ssal_tamp.scripts.seed [--name "데모 카페"]

Only the SHA-256 of the key is stored. If the key is lost, run the script again
to create another key for a new store (or revoke and re-issue in a later task).
"""

import argparse
import asyncio

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ssal_tamp.core.config import get_settings
from ssal_tamp.core.db import make_engine, make_sessionmaker
from ssal_tamp.core.security import generate_token, hash_token
from ssal_tamp.models import Store, StoreKey

STORE_KEY_PREFIX = "sk_live_"


async def seed_demo_store(
    sessionmaker: async_sessionmaker[AsyncSession], name: str
) -> tuple[Store, str]:
    """Create a promoted demo store + one store key. Returns (store, plaintext_key)."""
    plaintext_key = STORE_KEY_PREFIX + generate_token()
    async with sessionmaker() as session, session.begin():
        store = Store(
            name=name,
            stamp_goal=10,
            reward_text="아메리카노 1잔 무료",
            cooldown_sec=600,
            is_promoted=True,
            promo_text="오픈 기념 스탬프 2배 이벤트",
        )
        session.add(store)
        await session.flush()
        session.add(StoreKey(store_id=store.id, key_hash=hash_token(plaintext_key), label="seed"))
    return store, plaintext_key


async def _main(name: str) -> None:
    engine = make_engine(get_settings().database_url)
    try:
        store, key = await seed_demo_store(make_sessionmaker(engine), name)
    finally:
        await engine.dispose()
    print(f"Created store {store.name!r} public_id={store.public_id}")
    print("Store key (shown once, only its hash is stored):")
    print(key)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--name", default="데모 카페")
    args = parser.parse_args()
    asyncio.run(_main(args.name))


if __name__ == "__main__":
    main()
