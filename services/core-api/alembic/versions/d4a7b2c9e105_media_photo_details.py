"""Add photo preparation and suggestion columns to media (photo-intake D5)."""

import sqlalchemy as sa
from alembic import op

revision = "d4a7b2c9e105"
down_revision = "c71e9a01ce14"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "media", sa.Column("prepared_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "media",
        sa.Column("details_read_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column("media", sa.Column("suggested_taken_on", sa.Date(), nullable=True))
    op.add_column(
        "media", sa.Column("suggested_place", sa.String(length=255), nullable=True)
    )
    # Existing rows stay readable: they are ready as of when they were created.
    op.execute("UPDATE media SET prepared_at = created_at")


def downgrade() -> None:
    op.drop_column("media", "suggested_place")
    op.drop_column("media", "suggested_taken_on")
    op.drop_column("media", "details_read_at")
    op.drop_column("media", "prepared_at")
