"""stores.manual_issue_enabled: the owner's switch for manual QR issuance

Revision ID: d4f1a6b7c8e9
Revises: c3d9e8f1a2b4
Create Date: 2026-12-11 09:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d4f1a6b7c8e9"
down_revision: str | Sequence[str] | None = "c3d9e8f1a2b4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema. Existing stores keep issuing manually until their owner turns it off.

    The default stays in the database: the previous release still inserts stores without
    this column while a deploy is in progress."""
    op.add_column(
        "stores",
        sa.Column("manual_issue_enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
    )


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table("stores") as batch_op:
        batch_op.drop_column("manual_issue_enabled")
