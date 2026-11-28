"""Keep the published result while an update is under review."""

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("competition_entries", sa.Column("previous_result", sa.JSON(), nullable=True))


def downgrade():
    op.drop_column("competition_entries", "previous_result")
