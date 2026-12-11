"""The Alembic migration must produce exactly the models' schema."""

import io
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

from ssal_tamp.models import Base

WAS_DIR = Path(__file__).resolve().parents[1]


def _config(db: Path) -> Config:
    cfg = Config(str(WAS_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(WAS_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite+aiosqlite:///{db.as_posix()}")
    cfg.attributes["configure_logger"] = False
    return cfg


def test_upgrade_matches_models(tmp_path: Path) -> None:
    db = tmp_path / "mig.db"
    cfg = _config(db)

    command.upgrade(cfg, "head")
    command.check(cfg)  # raises if autogenerate would detect differences

    eng = create_engine(f"sqlite:///{db.as_posix()}")
    try:
        tables = set(inspect(eng).get_table_names()) - {"alembic_version"}
    finally:
        eng.dispose()
    assert tables == set(Base.metadata.tables)

    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    command.check(cfg)


def test_initial_downgrade_drops_no_index_by_itself() -> None:
    """MySQL refuses to drop an index a foreign key needs (error 1553), which SQLite never
    notices, so inspect the MySQL SQL of the downgrade (offline mode, no server)."""
    cfg = _config(Path("unused.db"))
    cfg.set_main_option("sqlalchemy.url", "mysql+aiomysql://u:p@localhost/db")
    cfg.output_buffer = io.StringIO()
    command.downgrade(cfg, "5e4bc4a3c639:base", sql=True)
    sql = cfg.output_buffer.getvalue()
    assert "DROP TABLE stamp_logs" in sql
    assert "DROP INDEX" not in sql


PREVIOUS = "a7c1d2e3f4b5"


def test_qr_audit_migration_keeps_data_both_ways(tmp_path: Path) -> None:
    db = tmp_path / "data.db"
    cfg = _config(db)
    command.upgrade(cfg, PREVIOUS)
    eng = create_engine(f"sqlite:///{db.as_posix()}")
    old_token = text(
        "INSERT INTO qr_tokens (id, token_hash, store_id, type, count, expires_at, created_at)"
        " VALUES (:id, :id, 1, 'accumulate', 1, '2026-01-01', '2026-01-01')"
    )
    try:
        with eng.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO stores (id, public_id, name, stamp_goal, reward_text,"
                    " cooldown_sec, is_promoted, created_at)"
                    " VALUES (1, 'p', 's', 10, '', 0, 0, '2026-01-01')"
                )
            )
            conn.execute(text("INSERT INTO store_keys VALUES (1, 1, 'h', 'k', NULL, '2026-01-01')"))
            conn.execute(old_token, {"id": "t1"})

        command.upgrade(cfg, "head")
        command.check(cfg)
        with eng.connect() as conn:
            row = conn.execute(
                text(
                    "SELECT state, reason, issued_by_key_id, issued_by_user_id, order_ref"
                    " FROM qr_tokens"
                )
            ).one()
            assert tuple(row) == ("manual", None, None, None, None)
            assert conn.scalar(text("SELECT last_used_at FROM store_keys")) is None
            assert conn.scalar(text("SELECT manual_issue_enabled FROM stores")) == 1
        # The backfill default is gone: a new row has to state it.
        with pytest.raises(IntegrityError), eng.begin() as conn:
            conn.execute(old_token, {"id": "t2"})

        command.downgrade(cfg, PREVIOUS)
        insp = inspect(eng)
        assert "store_members" not in insp.get_table_names()
        assert "state" not in {c["name"] for c in insp.get_columns("qr_tokens")}
        assert "last_used_at" not in {c["name"] for c in insp.get_columns("store_keys")}
        with eng.connect() as conn:
            assert conn.scalar(text("SELECT id FROM qr_tokens")) == "t1"

        command.upgrade(cfg, "head")
        command.check(cfg)
    finally:
        eng.dispose()
