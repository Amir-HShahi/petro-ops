"""Add the RAG chunk index: embeddings and full text of KnowledgeChunks (ADR 0014).

Each row copies one `knowledge_chunk` with the fields retrieval filters on, so a
search reads one table. The copies are RAG's own, so there is no foreign key into
the Knowledge Management tables.

- `item_date` is the `created_at` of the chunk's `knowledge_version`.
- `document_type` is `metadata->>'document_type'` of that version, or NULL.
- `heading_path` and `metadata` are jsonb, as in `knowledge_chunk`.

Revision ID: 0011
Revises: 0010
"""

from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create the pgvector extension, the table and its indexes."""
    op.execute(
        """
        CREATE EXTENSION IF NOT EXISTS vector;

        CREATE TABLE rag_chunk_index (
            chunk_id text PRIMARY KEY,
            knowledge_item_id text NOT NULL,
            version_tag text NOT NULL,
            owner_node_id text NOT NULL,
            confidentiality text NOT NULL
                CHECK (confidentiality IN ('public', 'internal', 'confidential')),
            document_type text,
            item_date timestamptz NOT NULL,
            metadata jsonb NOT NULL,
            heading_path jsonb NOT NULL,
            page_or_section text,
            chunk_order integer NOT NULL,
            text text NOT NULL,
            token_count integer NOT NULL,
            -- embeddinggemma:300m returns 768 dimensions (models/manifest.yaml).
            embedding vector(768) NOT NULL,
            -- The English config, because the fixtures and questions are in English.
            text_search tsvector
                GENERATED ALWAYS AS (to_tsvector('english', text)) STORED,
            embedding_model text NOT NULL,
            indexed_at timestamptz NOT NULL
        );

        CREATE INDEX rag_chunk_index_by_embedding
            ON rag_chunk_index USING hnsw (embedding vector_cosine_ops);
        CREATE INDEX rag_chunk_index_by_text_search
            ON rag_chunk_index USING gin (text_search);
        CREATE INDEX rag_chunk_index_by_owner ON rag_chunk_index (owner_node_id);
        CREATE INDEX rag_chunk_index_by_version
            ON rag_chunk_index (knowledge_item_id, version_tag);
        """
    )


def downgrade() -> None:
    """Drop the table and keep the `vector` extension."""
    # The extension lives in `public`, where other objects may depend on it, so
    # dropping it would fail on a shared database. Upgrade creates it only if missing.
    op.execute("DROP TABLE rag_chunk_index;")
