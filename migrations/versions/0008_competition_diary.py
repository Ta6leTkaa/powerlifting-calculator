"""Backfill personal diary records from current competition submissions."""

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(
        sa.text("""
        INSERT INTO total_results
            (user_id, squat, bench, deadlift, bodyweight, sex, formula_version,
             performed_on, submission_key, created_at, updated_at)
        SELECT e.user_id, e.squat, e.bench, e.deadlift, e.bodyweight, e.sex, e.formula_version,
               c.performed_on, 'competition:' || CAST(e.id AS VARCHAR),
               CURRENT_TIMESTAMP, CURRENT_TIMESTAMP
        FROM competition_entries e JOIN competitions c ON c.id = e.competition_id
        WHERE c.movement = 'total' AND e.bodyweight IS NOT NULL
    """)
    )
    for movement in ("squat", "bench", "deadlift"):
        op.execute(
            sa.text(f"""
            INSERT INTO lift_results
                (user_id, movement, lifted, bodyweight, sex, formula_version,
                 performed_on, submission_key, total_result_id, created_at, updated_at)
            SELECT e.user_id, '{movement}', e.{movement}, e.bodyweight, e.sex, e.formula_version,
                   c.performed_on,
                   CASE WHEN t.id IS NULL THEN 'competition:' || CAST(e.id AS VARCHAR)
                        ELSE 'total:' || CAST(t.id AS VARCHAR) || ':' || '{movement}' END,
                   t.id, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP
            FROM competition_entries e JOIN competitions c ON c.id = e.competition_id
            LEFT JOIN total_results t ON t.user_id = e.user_id
                AND t.submission_key = 'competition:' || CAST(e.id AS VARCHAR)
            WHERE c.movement IN ('total', '{movement}') AND e.bodyweight IS NOT NULL
        """)
        )


def downgrade():
    op.execute(
        sa.text("""
        DELETE FROM lift_results WHERE submission_key LIKE 'competition:%'
            OR total_result_id IN (SELECT id FROM total_results WHERE submission_key LIKE 'competition:%')
    """)
    )
    op.execute(sa.text("DELETE FROM total_results WHERE submission_key LIKE 'competition:%'"))
