"""Add single-lift competition categories."""

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "competitions", sa.Column("movement", sa.String(8), nullable=False, server_default="total")
    )


def downgrade():
    connection = op.get_bind()
    if connection.scalar(sa.text("SELECT count(*) FROM competitions WHERE movement <> 'total'")):
        raise RuntimeError("Single-lift competitions must be removed before this downgrade.")
    op.drop_column("competitions", "movement")
