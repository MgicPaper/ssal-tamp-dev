"""The Alembic migration must produce exactly the models' schema."""

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect

from ssal_tamp.models import Base

WAS_DIR = Path(__file__).resolve().parents[1]


def test_upgrade_matches_models(tmp_path: Path) -> None:
    db = tmp_path / "mig.db"
    cfg = Config(str(WAS_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(WAS_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite+aiosqlite:///{db.as_posix()}")
    cfg.attributes["configure_logger"] = False

    command.upgrade(cfg, "head")
    command.check(cfg)  # raises if autogenerate would detect differences

    eng = create_engine(f"sqlite:///{db.as_posix()}")
    try:
        tables = set(inspect(eng).get_table_names()) - {"alembic_version"}
    finally:
        eng.dispose()
    assert tables == set(Base.metadata.tables)

    command.downgrade(cfg, "base")
