"""Add recording metadata and resumable upload state."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "a92bd817ac03"
down_revision = "b36ae5deccaf"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("media", sa.Column("duration_ms", sa.Integer()))
    op.add_column("media", sa.Column("consent", postgresql.JSONB()))
    op.create_table(
        "media_uploads",
        sa.Column(
            "media_id",
            sa.Uuid(),
            sa.ForeignKey("media.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("upload_id", sa.Text(), nullable=False),
        sa.Column("part_size", sa.BigInteger(), nullable=False),
        sa.Column("part_count", sa.Integer(), nullable=False),
        sa.Column("declared_size", sa.BigInteger(), nullable=False),
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False, index=True),
    )


def downgrade() -> None:
    op.drop_table("media_uploads")
    op.drop_column("media", "consent")
    op.drop_column("media", "duration_ms")
