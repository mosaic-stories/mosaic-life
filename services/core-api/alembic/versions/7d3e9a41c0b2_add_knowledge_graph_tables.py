"""add knowledge graph tables and kg_edges view

Revision ID: 7d3e9a41c0b2
Revises: 6a4b21705b13
Create Date: 2026-11-28 12:00:00.000000

"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

# revision identifiers, used by Alembic.
revision = "7d3e9a41c0b2"
down_revision = "6a4b21705b13"
branch_labels = None
depends_on = None


KG_EDGES_VIEW = """
CREATE VIEW kg_edges AS
-- Entity-to-entity claims. Status is exposed, not filtered: the read layer
-- excludes disputed claims and applies story visibility through evidence.
SELECT
    c.legacy_id AS legacy_id,
    'node'::text AS src_kind,
    c.subject_node_id AS src_id,
    'node'::text AS dst_kind,
    c.object_node_id AS dst_id,
    c.predicate AS edge_type,
    c.qualifier AS qualifier,
    c.id AS claim_id,
    c.status AS status,
    c.confidence AS confidence
FROM kg_claims c
WHERE c.object_node_id IS NOT NULL
UNION ALL
-- Story-to-entity evidence on identity claims (role: about, mentions,
-- set_at, references).
SELECT
    c.legacy_id,
    'story'::text,
    e.story_id,
    'node'::text,
    c.subject_node_id,
    e.role,
    NULL::text,
    c.id,
    c.status,
    e.confidence
FROM kg_claim_evidence e
JOIN kg_claims c ON c.id = e.claim_id
WHERE c.predicate = 'is_a'
UNION ALL
-- Member-to-subject: a member's declared relationship to the legacy's person.
-- The relationship text is exposed in qualifier; the read layer categorizes it.
SELECT
    l.id,
    'user'::text,
    r.legacy_member_user_id,
    'person'::text,
    l.person_id,
    'declared_relationship'::text,
    r.relationship_type,
    NULL::uuid,
    NULL::text,
    NULL::double precision
FROM relationships r
JOIN legacies l ON l.id = r.legacy_member_legacy_id
WHERE r.legacy_member_legacy_id IS NOT NULL
  AND r.legacy_member_user_id IS NOT NULL
UNION ALL
-- Story authorship, one row per legacy the story is attached to.
SELECT
    sl.legacy_id,
    'user'::text,
    s.author_id,
    'story'::text,
    s.id,
    'authored'::text,
    NULL::text,
    NULL::uuid,
    NULL::text,
    NULL::double precision
FROM stories s
JOIN story_legacies sl ON sl.story_id = s.id
UNION ALL
-- Active legacy links, emitted in both directions.
SELECT
    k.requester_legacy_id,
    'legacy'::text,
    k.requester_legacy_id,
    'legacy'::text,
    k.target_legacy_id,
    'linked_to'::text,
    NULL::text,
    NULL::uuid,
    NULL::text,
    NULL::double precision
FROM legacy_links k
WHERE k.status = 'active'
UNION ALL
SELECT
    k.target_legacy_id,
    'legacy'::text,
    k.target_legacy_id,
    'legacy'::text,
    k.requester_legacy_id,
    'linked_to'::text,
    NULL::text,
    NULL::uuid,
    NULL::text,
    NULL::double precision
FROM legacy_links k
WHERE k.status = 'active'
"""


def _in_list(column: str, values: tuple[str, ...]) -> str:
    quoted = ", ".join(f"'{v}'" for v in values)
    return f"{column} IN ({quoted})"


def upgrade() -> None:
    op.create_table(
        "kg_nodes",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("legacy_id", sa.UUID(), nullable=False),
        sa.Column("type", sa.String(20), nullable=False),
        sa.Column("name", sa.String(300), nullable=False),
        sa.Column("name_key", sa.String(300), nullable=False),
        sa.Column(
            "attrs", JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False
        ),
        sa.Column("person_id", sa.UUID(), nullable=True),
        sa.Column("merged_into_id", sa.UUID(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["legacy_id"], ["legacies.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["person_id"], ["persons.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["merged_into_id"], ["kg_nodes.id"], ondelete="SET NULL"
        ),
        sa.CheckConstraint(
            _in_list("type", ("person", "place", "event", "object")),
            name="ck_kg_nodes_type",
        ),
    )
    op.create_index("ix_kg_nodes_legacy_id", "kg_nodes", ["legacy_id"])
    op.create_index(
        "uq_kg_nodes_legacy_type_name_key",
        "kg_nodes",
        ["legacy_id", "type", "name_key"],
        unique=True,
        postgresql_where=sa.text("merged_into_id IS NULL"),
    )

    op.create_table(
        "kg_claims",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("legacy_id", sa.UUID(), nullable=False),
        sa.Column("subject_node_id", sa.UUID(), nullable=False),
        sa.Column("predicate", sa.String(50), nullable=False),
        sa.Column("object_node_id", sa.UUID(), nullable=True),
        sa.Column("object_value", sa.Text(), nullable=True),
        sa.Column("qualifier", sa.Text(), nullable=True),
        sa.Column("source_kind", sa.String(20), nullable=False),
        sa.Column("asserted_by_user_id", sa.UUID(), nullable=True),
        sa.Column("model_id", sa.String(200), nullable=True),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("status", sa.String(20), server_default="proposed", nullable=False),
        sa.Column("claim_key", sa.String(64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["legacy_id"], ["legacies.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["subject_node_id"], ["kg_nodes.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["object_node_id"], ["kg_nodes.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["asserted_by_user_id"], ["users.id"], ondelete="SET NULL"
        ),
        sa.UniqueConstraint(
            "legacy_id", "claim_key", name="uq_kg_claims_legacy_claim_key"
        ),
        sa.CheckConstraint(
            _in_list("status", ("proposed", "confirmed", "disputed")),
            name="ck_kg_claims_status",
        ),
        sa.CheckConstraint(
            _in_list("source_kind", ("extraction", "member", "app")),
            name="ck_kg_claims_source_kind",
        ),
        sa.CheckConstraint(
            "object_node_id IS NULL OR object_value IS NULL",
            name="ck_kg_claims_single_object",
        ),
    )
    op.create_index("ix_kg_claims_legacy_id", "kg_claims", ["legacy_id"])
    op.create_index("ix_kg_claims_subject_node_id", "kg_claims", ["subject_node_id"])
    op.create_index("ix_kg_claims_object_node_id", "kg_claims", ["object_node_id"])

    op.create_table(
        "kg_claim_evidence",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("claim_id", sa.UUID(), nullable=False),
        sa.Column("story_id", sa.UUID(), nullable=False),
        sa.Column("role", sa.String(20), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["claim_id"], ["kg_claims.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["story_id"], ["stories.id"], ondelete="CASCADE"),
        sa.UniqueConstraint(
            "claim_id", "story_id", name="uq_kg_claim_evidence_claim_story"
        ),
        sa.CheckConstraint(
            _in_list("role", ("about", "mentions", "set_at", "references")),
            name="ck_kg_claim_evidence_role",
        ),
    )
    op.create_index("ix_kg_claim_evidence_story_id", "kg_claim_evidence", ["story_id"])

    op.create_table(
        "kg_claim_votes",
        sa.Column("claim_id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("vote", sa.String(20), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("claim_id", "user_id"),
        sa.ForeignKeyConstraint(["claim_id"], ["kg_claims.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.CheckConstraint(
            _in_list("vote", ("confirm", "dispute")), name="ck_kg_claim_votes_vote"
        ),
    )

    op.add_column(
        "stories",
        sa.Column("knowledge_extracted_at", sa.DateTime(timezone=True), nullable=True),
    )

    op.execute(KG_EDGES_VIEW)


def downgrade() -> None:
    op.execute("DROP VIEW IF EXISTS kg_edges")
    op.drop_column("stories", "knowledge_extracted_at")
    op.drop_table("kg_claim_votes")
    op.drop_index("ix_kg_claim_evidence_story_id", table_name="kg_claim_evidence")
    op.drop_table("kg_claim_evidence")
    op.drop_index("ix_kg_claims_object_node_id", table_name="kg_claims")
    op.drop_index("ix_kg_claims_subject_node_id", table_name="kg_claims")
    op.drop_index("ix_kg_claims_legacy_id", table_name="kg_claims")
    op.drop_table("kg_claims")
    op.drop_index("uq_kg_nodes_legacy_type_name_key", table_name="kg_nodes")
    op.drop_index("ix_kg_nodes_legacy_id", table_name="kg_nodes")
    op.drop_table("kg_nodes")
