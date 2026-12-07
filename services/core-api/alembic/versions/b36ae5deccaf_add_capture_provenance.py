"""add capture provenance to stories and media

``stories.from_capture`` and ``media.from_capture`` mark a story made from a
capture and the private source files a capture accepted. The mark is never
cleared: detaching a source, deleting the capture or restoring an old version
of the story keeps it, so the capture sharing policy (no public publication,
no public or gallery placement of a source) still applies. See the
page-to-story OpenSpec change (design D9) and story-attachments design D1.

Existing rows start unmarked. Downgrade drops both columns; the rule then
rests on ``source`` attachments alone, as before.

Revision ID: b36ae5deccaf
Revises: b4e81c2f9a07
Create Date: 2026-12-07 10:00:00.000000

"""

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = "b36ae5deccaf"
down_revision = "b4e81c2f9a07"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "stories",
        sa.Column(
            "from_capture",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
        ),
    )
    op.add_column(
        "media",
        sa.Column(
            "from_capture",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("media", "from_capture")
    op.drop_column("stories", "from_capture")
