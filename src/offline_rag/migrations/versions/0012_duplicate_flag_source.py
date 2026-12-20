"""Record which check found each DuplicateFlag: lexical shingles or embeddings (ADR 0010, F10).

Existing rows were all found by the lexical check, so the column defaults to
`lexical`. The source joins the key, so both checks can flag the same pair of items.

Revision ID: 0012
Revises: 0011
"""

from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add the `source` column and make it part of the key."""
    op.execute(
        """
        ALTER TABLE knowledge_duplicate_flag
            ADD COLUMN source text NOT NULL DEFAULT 'lexical'
                CHECK (source IN ('lexical', 'embedding'));

        ALTER TABLE knowledge_duplicate_flag DROP CONSTRAINT knowledge_duplicate_flag_pkey;
        ALTER TABLE knowledge_duplicate_flag
            ADD PRIMARY KEY (item_id, version_tag, existing_item_id, source);
        """
    )


def downgrade() -> None:
    """Drop the embedding flags, which the older code cannot tell apart, then the column."""
    op.execute(
        """
        DELETE FROM knowledge_duplicate_flag WHERE source = 'embedding';

        ALTER TABLE knowledge_duplicate_flag DROP CONSTRAINT knowledge_duplicate_flag_pkey;
        ALTER TABLE knowledge_duplicate_flag
            ADD PRIMARY KEY (item_id, version_tag, existing_item_id);
        ALTER TABLE knowledge_duplicate_flag DROP COLUMN source;
        """
    )
