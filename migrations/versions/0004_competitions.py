"""Private competitions with membership and result approval."""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "competitions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("organizer_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("title", sa.String(80), nullable=False),
        sa.Column("performed_on", sa.Date(), nullable=False),
        sa.Column("invite", sa.String(40), nullable=False, unique=True),
    )
    op.create_index("ix_competitions_organizer_id", "competitions", ["organizer_id"])
    op.create_table(
        "competition_entries",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("competition_id", sa.Integer(), sa.ForeignKey("competitions.id"), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        *(
            sa.Column(name, sa.Numeric(6, 2))
            for name in ("bodyweight", "squat", "bench", "deadlift")
        ),
        sa.Column("sex", sa.String(10)),
        sa.Column("formula_version", sa.String(32)),
        sa.Column("comment", sa.String(300)),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.UniqueConstraint("competition_id", "user_id"),
        sa.CheckConstraint(
            "status IN ('joined_pending','admitted','submitted','returned','approved')"
        ),
        sa.CheckConstraint(
            "status IN ('joined_pending','admitted') OR "
            "(bodyweight IS NOT NULL AND squat IS NOT NULL AND bench IS NOT NULL "
            "AND deadlift IS NOT NULL AND sex IS NOT NULL AND formula_version IS NOT NULL)"
        ),
    )
    op.create_index("ix_competition_entries_user_id", "competition_entries", ["user_id"])


def downgrade():
    op.drop_table("competition_entries")
    op.drop_table("competitions")
