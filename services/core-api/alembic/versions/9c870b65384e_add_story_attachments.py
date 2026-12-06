"""add media.confirmed_at and story_attachments

media.confirmed_at marks a confirmed upload. Every existing row is backfilled
to its created_at, because those rows are shown today and must keep showing.
New rows start null until confirmed. story_attachments links a story to the
media its author attached. See the story-attachments OpenSpec change (D2, D4).

Revision ID: 9c870b65384e
Revises: a4d8e2f6b190
Create Date: 2026-12-05 16:00:00.000000

"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = "9c870b65384e"
down_revision = "a4d8e2f6b190"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "media",
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.execute("UPDATE media SET confirmed_at = created_at WHERE confirmed_at IS NULL")

    op.create_table(
        "story_attachments",
        sa.Column("story_id", sa.UUID(), nullable=False),
        sa.Column("media_id", sa.UUID(), nullable=False),
        sa.Column("role", sa.String(20), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("range", postgresql.JSONB(), nullable=True),
        sa.Column("added_by", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "role IN ('source', 'illustration')",
            name="ck_story_attachments_role",
        ),
        sa.CheckConstraint(
            "range IS NULL OR jsonb_typeof(range) = 'object'",
            name="ck_story_attachments_range_object",
        ),
        sa.ForeignKeyConstraint(["story_id"], ["stories.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["media_id"], ["media.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["added_by"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("story_id", "media_id"),
    )
    # The primary key serves lookups by story. This serves the media read
    # rule's attachment lookup and the cascade when media is deleted.
    op.create_index("ix_story_attachments_media_id", "story_attachments", ["media_id"])


def downgrade() -> None:
    op.drop_index("ix_story_attachments_media_id", table_name="story_attachments")
    op.drop_table("story_attachments")
    op.drop_column("media", "confirmed_at")
