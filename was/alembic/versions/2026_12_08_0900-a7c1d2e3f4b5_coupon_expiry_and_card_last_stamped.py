"""coupon expires_at and stamp_card last_stamped_at

Revision ID: a7c1d2e3f4b5
Revises: 5e4bc4a3c639
Create Date: 2026-12-08 09:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

# revision identifiers, used by Alembic.
revision: str = "a7c1d2e3f4b5"
down_revision: str | Sequence[str] | None = "5e4bc4a3c639"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_DT = sa.DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql")


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column("coupons", sa.Column("expires_at", _DT, nullable=True))
    op.add_column("stamp_cards", sa.Column("last_stamped_at", _DT, nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table("stamp_cards") as batch_op:
        batch_op.drop_column("last_stamped_at")
    with op.batch_alter_table("coupons") as batch_op:
        batch_op.drop_column("expires_at")
