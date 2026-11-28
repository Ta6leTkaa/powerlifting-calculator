"""Persist scoring preferences for profiles and competitions."""

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade():
    for table in ("users", "competitions"):
        op.add_column(
            table, sa.Column("scoring", sa.String(8), nullable=False, server_default="wilks")
        )


def downgrade():
    for table in ("competitions", "users"):
        op.drop_column(table, "scoring")
