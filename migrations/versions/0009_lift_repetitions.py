"""Store original repetition counts for personal lifts."""

import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "lift_results", sa.Column("reps", sa.Integer(), nullable=False, server_default="1")
    )


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT count(*) FROM lift_results WHERE reps <> 1")):
        raise RuntimeError("Export or remove multi-rep sets before downgrading.")
    op.drop_column("lift_results", "reps")
