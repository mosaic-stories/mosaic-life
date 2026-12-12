"""Allow recording captures and track transcript progress separately."""

import sqlalchemy as sa
from alembic import op

revision = "c71e9a01ce14"
down_revision = "a92bd817ac03"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("ck_captures_kind", "captures", type_="check")
    op.create_check_constraint(
        "ck_captures_kind", "captures", "kind IN ('page','recording')"
    )
    op.add_column("captures", sa.Column("transcript_status", sa.String(16)))


def downgrade() -> None:
    op.drop_constraint("ck_captures_kind", "captures", type_="check")
    op.create_check_constraint("ck_captures_kind", "captures", "kind = 'page'")
    op.drop_column("captures", "transcript_status")
