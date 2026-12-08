"""QR issuance audit columns, store_keys.last_used_at, store_members

Revision ID: c3d9e8f1a2b4
Revises: a7c1d2e3f4b5
Create Date: 2026-12-08 18:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

# revision identifiers, used by Alembic.
revision: str = "c3d9e8f1a2b4"
down_revision: str | Sequence[str] | None = "a7c1d2e3f4b5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_DT = sa.DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql")
_BIGINT = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "store_members",
        sa.Column("user_id", sa.String(length=36), autoincrement=False, nullable=False),
        sa.Column("store_id", _BIGINT, autoincrement=False, nullable=False),
        sa.Column("role", sa.String(length=8), nullable=False),
        sa.Column("created_at", _DT, nullable=False),
        sa.CheckConstraint("role IN ('owner', 'staff')", name=op.f("ck_store_members_role")),
        sa.ForeignKeyConstraint(
            ["store_id"], ["stores.id"], name=op.f("fk_store_members_store_id_stores")
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_store_members_user_id_users")
        ),
        sa.PrimaryKeyConstraint("user_id", "store_id", name=op.f("pk_store_members")),
    )
    op.create_index(op.f("ix_store_members_store_id"), "store_members", ["store_id"])

    op.add_column("store_keys", sa.Column("last_used_at", _DT, nullable=True))

    # The server default backfills existing rows as 'manual'; it is dropped below so new
    # inserts must state it.
    op.add_column(
        "qr_tokens",
        sa.Column("state", sa.String(length=8), nullable=False, server_default="manual"),
    )
    with op.batch_alter_table("qr_tokens") as batch_op:
        batch_op.alter_column(
            "state", existing_type=sa.String(length=8), existing_nullable=False, server_default=None
        )
        batch_op.add_column(sa.Column("reason", sa.String(length=200), nullable=True))
        batch_op.add_column(sa.Column("issued_by_key_id", _BIGINT, nullable=True))
        batch_op.add_column(sa.Column("issued_by_user_id", sa.String(length=36), nullable=True))
        batch_op.add_column(sa.Column("order_ref", sa.String(length=64), nullable=True))
        batch_op.create_index(op.f("ix_qr_tokens_issued_by_key_id"), ["issued_by_key_id"])
        batch_op.create_index(op.f("ix_qr_tokens_issued_by_user_id"), ["issued_by_user_id"])
        batch_op.create_foreign_key(
            op.f("fk_qr_tokens_issued_by_key_id_store_keys"),
            "store_keys",
            ["issued_by_key_id"],
            ["id"],
        )
        batch_op.create_foreign_key(
            op.f("fk_qr_tokens_issued_by_user_id_users"), "users", ["issued_by_user_id"], ["id"]
        )
        batch_op.create_unique_constraint(
            op.f("uq_qr_tokens_store_id_order_ref"), ["store_id", "order_ref"]
        )
        batch_op.create_check_constraint(op.f("ck_qr_tokens_state"), "state IN ('auto', 'manual')")
        batch_op.create_check_constraint(
            op.f("ck_qr_tokens_single_issuer"),
            "issued_by_key_id IS NULL OR issued_by_user_id IS NULL",
        )


def downgrade() -> None:
    """Downgrade schema. Drops the audit data and all store memberships."""
    # Order matters on MySQL: checks and foreign keys go before their indexes / columns.
    with op.batch_alter_table("qr_tokens") as batch_op:
        batch_op.drop_constraint(op.f("ck_qr_tokens_single_issuer"), type_="check")
        batch_op.drop_constraint(op.f("ck_qr_tokens_state"), type_="check")
        batch_op.drop_constraint(op.f("fk_qr_tokens_issued_by_user_id_users"), type_="foreignkey")
        batch_op.drop_constraint(
            op.f("fk_qr_tokens_issued_by_key_id_store_keys"), type_="foreignkey"
        )
        batch_op.drop_constraint(op.f("uq_qr_tokens_store_id_order_ref"), type_="unique")
        batch_op.drop_index(op.f("ix_qr_tokens_issued_by_user_id"))
        batch_op.drop_index(op.f("ix_qr_tokens_issued_by_key_id"))
        batch_op.drop_column("order_ref")
        batch_op.drop_column("issued_by_user_id")
        batch_op.drop_column("issued_by_key_id")
        batch_op.drop_column("reason")
        batch_op.drop_column("state")
    with op.batch_alter_table("store_keys") as batch_op:
        batch_op.drop_column("last_used_at")
    # Dropping the table drops its index; MySQL refuses to drop an FK's index on its own.
    op.drop_table("store_members")
