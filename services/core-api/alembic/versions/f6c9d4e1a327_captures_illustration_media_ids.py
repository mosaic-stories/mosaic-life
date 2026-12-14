"""Add captures.illustration_media_ids (photo-intake D9).

A recording capture names up to ten photos when it is created. The ids are held
here, in order, until the capture makes its draft and attaches them as
illustrations. No foreign key: a photo deleted in between is skipped at draft.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "f6c9d4e1a327"
down_revision = "e5b8c3d0f216"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "captures",
        sa.Column(
            "illustration_media_ids",
            postgresql.JSONB(none_as_null=True),
            nullable=True,
        ),
    )


def downgrade() -> None:
    op.drop_column("captures", "illustration_media_ids")
