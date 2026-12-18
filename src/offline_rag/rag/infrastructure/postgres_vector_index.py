"""The chunk index in Postgres with pgvector and full text search (ADR 0014, ADR 0015)."""

import json
from collections.abc import Sequence
from typing import Any

import structlog
from psycopg.rows import DictRow

from offline_rag.rag.domain.chunk_to_index import ChunkToIndex, Embedding
from offline_rag.rag.domain.metadata_filter import MetadataFilter
from offline_rag.rag.domain.retrieval_query import RetrievalQuery
from offline_rag.rag.domain.retrieval_scope import RetrievalScope, is_visible_at
from offline_rag.rag.domain.retrieved_chunk import RetrievedChunk, SimilarityScore
from offline_rag.rag.infrastructure.postgres_database import PostgresDatabase
from offline_rag.shared_kernel.confidentiality_level import ConfidentialityLevel

_log = structlog.get_logger()

_UPSERT = """
INSERT INTO rag_chunk_index (
    chunk_id, knowledge_item_id, version_tag, owner_node_id, confidentiality,
    document_type, item_date, metadata, heading_path, page_or_section, chunk_order,
    text, token_count, embedding, embedding_model, indexed_at
)
VALUES (
    %(chunk_id)s, %(knowledge_item_id)s, %(version_tag)s, %(owner_node_id)s,
    %(confidentiality)s, %(document_type)s, %(item_date)s::date::timestamp AT TIME ZONE 'UTC',
    %(metadata)s::jsonb, %(heading_path)s::jsonb, %(page_or_section)s, %(chunk_order)s,
    %(text)s, %(token_count)s, %(embedding)s::vector, %(embedding_model)s, now()
)
ON CONFLICT (chunk_id) DO UPDATE SET
    knowledge_item_id = EXCLUDED.knowledge_item_id,
    version_tag = EXCLUDED.version_tag,
    owner_node_id = EXCLUDED.owner_node_id,
    confidentiality = EXCLUDED.confidentiality,
    document_type = EXCLUDED.document_type,
    item_date = EXCLUDED.item_date,
    metadata = EXCLUDED.metadata,
    heading_path = EXCLUDED.heading_path,
    page_or_section = EXCLUDED.page_or_section,
    chunk_order = EXCLUDED.chunk_order,
    text = EXCLUDED.text,
    token_count = EXCLUDED.token_count,
    embedding = EXCLUDED.embedding,
    embedding_model = EXCLUDED.embedding_model,
    indexed_at = EXCLUDED.indexed_at
"""

# The active version is read from Knowledge Management's table at query time, so
# publishing a new version hides the old chunks without touching this index (ADR 0014).
_ACTIVE_JOIN = """
JOIN knowledge_item AS item
    ON item.item_id = chunk.knowledge_item_id
    AND item.active_version_tag = chunk.version_tag
"""

_FILTERS = """
chunk.owner_node_id = ANY(%(owner_node_ids)s)
AND chunk.confidentiality = ANY(%(confidentialities)s)
AND (%(document_type)s::text IS NULL OR chunk.document_type = %(document_type)s)
AND (%(from_date)s::date IS NULL
     OR (chunk.item_date AT TIME ZONE 'UTC')::date >= %(from_date)s::date)
AND (%(to_date)s::date IS NULL
     OR (chunk.item_date AT TIME ZONE 'UTC')::date <= %(to_date)s::date)
AND chunk.metadata @> %(metadata)s::jsonb
"""

_COLUMNS = """
chunk.chunk_id, chunk.knowledge_item_id, chunk.version_tag, chunk.chunk_order,
coalesce(chunk.page_or_section, '') AS page_or_section, chunk.text, chunk.token_count
"""

_SEARCH_BY_VECTOR = f"""
SELECT {_COLUMNS}, 1 - (chunk.embedding <=> %(embedding)s::vector) AS score
FROM rag_chunk_index AS chunk
{_ACTIVE_JOIN}
WHERE {_FILTERS}
ORDER BY chunk.embedding <=> %(embedding)s::vector, chunk.chunk_id
LIMIT %(limit)s
"""

# The words of a question are joined with OR, not AND, so a chunk that has only
# some of them still matches; ts_rank then puts the fuller matches first.
_KEYWORD_QUERY = (
    "(SELECT replace(plainto_tsquery('english', %(question)s)::text, '&', '|')::tsquery"
    " AS query) AS keyword"
)

_SEARCH_BY_KEYWORD = f"""
SELECT {_COLUMNS}, ts_rank(chunk.text_search, keyword.query) AS score
FROM rag_chunk_index AS chunk
{_ACTIVE_JOIN}
CROSS JOIN {_KEYWORD_QUERY}
WHERE chunk.text_search @@ keyword.query AND {_FILTERS}
ORDER BY score DESC, chunk.chunk_id
LIMIT %(limit)s
"""

_INDEXED_CHUNK_TOTAL = f"""
SELECT count(*) AS total FROM rag_chunk_index AS chunk {_ACTIVE_JOIN}
"""


def vector_literal(embedding: Embedding) -> str:
    """Return the pgvector text form of an embedding, such as `[0.1,0.2]`.

    The text form needs no client library for the `vector` type.
    """
    return "[" + ",".join(repr(float(value)) for value in embedding) + "]"


class PgVectorIndex:
    """Stores one row per chunk in `rag_chunk_index` and searches it.

    Scope, confidentiality, the active version and the metadata filter are all
    applied in SQL, so a search never loads a chunk it may not return.
    Every method raises `VectorIndexUnavailableError` when Postgres fails.
    """

    def __init__(self, database: PostgresDatabase, *, embedding_model: str) -> None:
        """Create the index.

        Args:
            database: The shared connection pool.
            embedding_model: Name of the model that made the embeddings, stored with each row.
        """
        self._database = database
        self._embedding_model = embedding_model

    def upsert(self, chunks: Sequence[ChunkToIndex], embeddings: Sequence[Embedding]) -> None:
        """Store chunks with their embeddings, replacing a chunk that has the same id."""
        if len(chunks) != len(embeddings):
            msg = "Each chunk needs exactly one embedding."
            raise ValueError(msg)
        rows = [
            self._row(chunk, embedding) for chunk, embedding in zip(chunks, embeddings, strict=True)
        ]
        with self._database.transaction("index") as connection, connection.cursor() as cursor:
            cursor.executemany(_UPSERT, rows)
        _log.debug("rag_chunks_upserted", chunk_count=len(rows))

    def search_by_vector(
        self,
        embedding: Embedding,
        *,
        scope: RetrievalScope,
        filters: MetadataFilter,
        limit: int,
    ) -> list[RetrievedChunk]:
        """Return up to `limit` chunks nearest to the embedding by cosine, best first.

        The score is the cosine similarity, from -1 to 1.
        """
        parameters = _filter_parameters(scope, filters, limit)
        parameters["embedding"] = vector_literal(embedding)
        return self._search("search_by_vector", _SEARCH_BY_VECTOR, parameters)

    def search_by_keyword(
        self,
        query: RetrievalQuery,
        *,
        scope: RetrievalScope,
        filters: MetadataFilter,
        limit: int,
    ) -> list[RetrievedChunk]:
        """Return up to `limit` chunks that share words with the query, best first.

        The score is the Postgres `ts_rank` of the chunk.
        """
        parameters = _filter_parameters(scope, filters, limit)
        parameters["question"] = query.text
        return self._search("search_by_keyword", _SEARCH_BY_KEYWORD, parameters)

    def delete_item_version(self, knowledge_item_id: str, version_tag: str) -> None:
        """Remove every chunk of one version of an item. Nothing happens when there are none."""
        with self._database.transaction("delete_item_version") as connection:
            connection.execute(
                "DELETE FROM rag_chunk_index WHERE knowledge_item_id = %s AND version_tag = %s",
                (knowledge_item_id, version_tag),
            )

    def indexed_chunk_count(self, knowledge_item_id: str, version_tag: str) -> int:
        """Return how many chunks of this version are stored, active or not."""
        with self._database.transaction("indexed_chunk_count") as connection:
            row = connection.execute(
                "SELECT count(*) AS total FROM rag_chunk_index"
                " WHERE knowledge_item_id = %s AND version_tag = %s",
                (knowledge_item_id, version_tag),
            ).fetchone()
        return _total(row)

    def indexed_chunk_total(self) -> int:
        """Return how many chunks of every item's active version are stored."""
        with self._database.transaction("indexed_chunk_total") as connection:
            row = connection.execute(_INDEXED_CHUNK_TOTAL).fetchone()
        return _total(row)

    def _search(self, operation: str, sql: str, parameters: dict[str, Any]) -> list[RetrievedChunk]:
        with self._database.transaction(operation) as connection:
            rows = connection.execute(sql, parameters).fetchall()
        return [_retrieved_chunk(row) for row in rows]

    def _row(self, chunk: ChunkToIndex, embedding: Embedding) -> dict[str, Any]:
        return {
            "chunk_id": chunk.chunk_id,
            "knowledge_item_id": chunk.knowledge_item_id,
            "version_tag": chunk.version_tag,
            "owner_node_id": chunk.owner_node_id.value,
            "confidentiality": chunk.confidentiality.value,
            "document_type": chunk.document_type,
            "item_date": chunk.document_date,
            "metadata": json.dumps(dict(chunk.metadata)),
            "heading_path": json.dumps(list(chunk.heading_path)),
            "page_or_section": chunk.page_or_section or None,
            "chunk_order": chunk.order,
            "text": chunk.text,
            "token_count": chunk.token_count,
            "embedding": vector_literal(embedding),
            "embedding_model": self._embedding_model,
        }


def _filter_parameters(
    scope: RetrievalScope, filters: MetadataFilter, limit: int
) -> dict[str, Any]:
    return {
        "owner_node_ids": sorted(node_id.value for node_id in scope.owner_node_ids),
        "confidentialities": [
            level.value
            for level in ConfidentialityLevel
            if is_visible_at(item_level=level, limit=scope.max_confidentiality)
        ],
        "document_type": filters.document_type,
        "from_date": filters.from_date,
        "to_date": filters.to_date,
        "metadata": json.dumps(dict(filters.metadata_equals)),
        "limit": limit,
    }


def _retrieved_chunk(row: DictRow) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=row["chunk_id"],
        knowledge_item_id=row["knowledge_item_id"],
        version_tag=row["version_tag"],
        order=row["chunk_order"],
        page_or_section=row["page_or_section"],
        text=row["text"],
        token_count=row["token_count"],
        score=SimilarityScore(float(row["score"])),
    )


def _total(row: DictRow | None) -> int:
    return int(row["total"]) if row is not None else 0
