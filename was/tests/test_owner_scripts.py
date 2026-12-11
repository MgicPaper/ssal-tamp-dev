"""scripts.add_owner and the seed script's optional owner."""

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ssal_tamp.models import Store, StoreKey, StoreMember, User
from ssal_tamp.models.base import utcnow
from ssal_tamp.scripts import add_owner as script
from ssal_tamp.scripts.seed import seed_demo_store


async def _user(sm: async_sessionmaker[AsyncSession], kakao_id: str, **kw) -> str:
    async with sm() as s, s.begin():
        user = User(kakao_id=kakao_id, **kw)
        s.add(user)
    return user.id


async def _members(sm: async_sessionmaker[AsyncSession]) -> list[tuple[str, str]]:
    async with sm() as s:
        rows = await s.execute(select(StoreMember.user_id, StoreMember.role))
        return [tuple(r) for r in rows]


async def _count(sm: async_sessionmaker[AsyncSession], model) -> int:
    async with sm() as s:
        return await s.scalar(select(func.count()).select_from(model))


async def test_add_owner_is_idempotent_and_promotes_staff(
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    store, _ = await seed_demo_store(sessionmaker, "카페")
    user_id = await _user(sessionmaker, "1")
    args = {"store_public_id": store.public_id, "user_id": user_id}

    assert (await script.add_owner(sessionmaker, **args)).startswith("Added")
    assert (await script.add_owner(sessionmaker, **args)).startswith("No change")
    assert await _members(sessionmaker) == [(user_id, "owner")]

    async with sessionmaker() as s, s.begin():
        (await s.get(StoreMember, (user_id, store.id))).role = "staff"
    assert (await script.add_owner(sessionmaker, **args)).startswith("Promoted")
    assert await _members(sessionmaker) == [(user_id, "owner")]


async def test_create_store_with_owner_is_idempotent(
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    user_id = await _user(sessionmaker, "1")
    args = {"name": "새 가게", "user_id": user_id}
    assert (await script.create_owned_store(sessionmaker, goal=5, **args)).startswith("Created")
    again = await script.create_owned_store(sessionmaker, goal=9, **args)
    assert again.startswith("No change") and "goal=5" in again
    async with sessionmaker() as s:
        store = (await s.scalars(select(Store))).one()
        assert (store.name, store.stamp_goal) == ("새 가게", 5)
    assert await _members(sessionmaker) == [(user_id, "owner")]


async def test_create_store_cooldown(sessionmaker: async_sessionmaker[AsyncSession]) -> None:
    user_id = await _user(sessionmaker, "1")
    out = await script.create_owned_store(
        sessionmaker, name="발표 카페", goal=3, user_id=user_id, cooldown=30
    )
    assert "cooldown=30s" in out
    await script.create_owned_store(sessionmaker, name="기본 카페", goal=3, user_id=user_id)
    async with sessionmaker() as s:
        rows = dict((await s.execute(select(Store.name, Store.cooldown_sec))).all())
    assert rows == {"발표 카페": 30, "기본 카페": 600}


async def test_unknown_or_withdrawn_targets_change_nothing(
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    user_id = await _user(sessionmaker, "1")
    gone = await _user(sessionmaker, "deleted:x", deleted_at=utcnow())
    with pytest.raises(LookupError, match="store"):
        await script.add_owner(sessionmaker, store_public_id="nope", user_id=user_id)
    for bad in ("nope", gone):
        with pytest.raises(LookupError, match="user"):
            await script.create_owned_store(sessionmaker, name="x", goal=3, user_id=bad)
        with pytest.raises(LookupError, match="user"):
            await seed_demo_store(sessionmaker, "데모", owner_user_id=bad)
    for model in (Store, StoreKey, StoreMember):
        assert await _count(sessionmaker, model) == 0


async def test_seed_can_attach_an_owner(sessionmaker: async_sessionmaker[AsyncSession]) -> None:
    user_id = await _user(sessionmaker, "1")
    await seed_demo_store(sessionmaker, "데모", owner_user_id=user_id)
    assert await _members(sessionmaker) == [(user_id, "owner")]


@pytest.mark.parametrize(
    "argv",
    [
        ["--user", "u"],
        ["--store", "p"],
        ["--store", "p", "--create-store", "n", "--user", "u"],
        ["--store", "p", "--goal", "3", "--user", "u"],
        ["--create-store", "  ", "--user", "u"],
        ["--create-store", "n" * 101, "--user", "u"],
        ["--create-store", "n", "--goal", "0", "--user", "u"],
        ["--create-store", "n", "--goal", "51", "--user", "u"],
        ["--create-store", "n", "--cooldown", "604801", "--user", "u"],
        ["--store", "p", "--cooldown", "30", "--user", "u"],
        ["--create-store", "n", "--cooldown", "-1", "--user", "u"],
    ],
)
def test_add_owner_argument_errors(argv: list[str], capsys: pytest.CaptureFixture) -> None:
    with pytest.raises(SystemExit) as exc:
        script.main(argv)
    assert exc.value.code == 2
    assert "error" in capsys.readouterr().err
