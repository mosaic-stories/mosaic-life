"""add media.upload_legacy_id and media_storage_cleanup

media.upload_legacy_id is the legacy a World upload was created for. It grants
no reads; it only lets confirmation check the upload's origin. It is nullable:
older media has no origin and keeps the existing confirmation path. Deleting
the legacy clears it (ON DELETE SET NULL) so the owner keeps the file.

media_storage_cleanup holds durable storage-object cleanup work. A row is
written in the same transaction that deletes media records and removed once
the object is gone. It has no foreign keys, so it outlives both the media row
and its owner. The storage key is unique, so enqueueing the same key twice is
idempotent. See the story-attachments OpenSpec change (D5, D8).

Revision ID: 3924e8482583
Revises: 9c870b65384e
Create Date: 2026-12-05 18:00:00.000000

"""

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = "3924e8482583"
down_revision = "9c870b65384e"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Existing rows stay NULL: no origin, existing confirmation path.
    op.add_column("media", sa.Column("upload_legacy_id", sa.UUID(), nullable=True))
    # Serves the SET NULL action on legacy delete and the origin lookup.
    op.create_index(
        op.f("ix_media_upload_legacy_id"), "media", ["upload_legacy_id"], unique=False
    )
    op.create_foreign_key(
        "fk_media_upload_legacy_id",
        "media",
        "legacies",
        ["upload_legacy_id"],
        ["id"],
        ondelete="SET NULL",
    )

    op.create_table(
        "media_storage_cleanup",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("storage_path", sa.String(500), nullable=False),
        sa.Column(
            "attempts", sa.Integer(), server_default=sa.text("0"), nullable=False
        ),
        sa.Column("last_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "storage_path", name="uq_media_storage_cleanup_storage_path"
        ),
    )


def downgrade() -> None:
    op.drop_table("media_storage_cleanup")
    op.drop_constraint("fk_media_upload_legacy_id", "media", type_="foreignkey")
    op.drop_index(op.f("ix_media_upload_legacy_id"), table_name="media")
    op.drop_column("media", "upload_legacy_id")
