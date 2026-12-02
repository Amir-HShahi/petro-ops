"""Reports embedding near-duplicates of an indexed version to Knowledge Management (F10)."""

from collections import defaultdict

import structlog

from offline_rag.knowledge.application.check_embedding_duplicates import (
    CheckEmbeddingDuplicatesHandler,
)
from offline_rag.knowledge.application.commands import (
    CheckEmbeddingDuplicates,
    EmbeddingSimilarity,
)
from offline_rag.knowledge.domain.version_tag import VersionTag
from offline_rag.rag.infrastructure.postgres_database import PostgresDatabase
from offline_rag.shared_kernel.node_identifier import NodeIdentifier

_log = structlog.get_logger()

_CANDIDATE_CHUNKS = """
SELECT chunk_id, owner_node_id
FROM rag_chunk_index
WHERE knowledge_item_id = %(item_id)s AND version_tag = %(version_tag)s
ORDER BY chunk_order, chunk_id
"""

# For each candidate chunk and each other active item of the same Node, the best
# cosine similarity of their chunks, when it reaches the overlap threshold.
_CLOSE_CHUNKS = """
SELECT
    candidate.chunk_id,
    other.knowledge_item_id AS existing_item_id,
    other.version_tag AS existing_version_tag,
    max(1 - (candidate.embedding <=> other.embedding)) AS similarity
FROM rag_chunk_index AS candidate
JOIN rag_chunk_index AS other
    ON other.owner_node_id = candidate.owner_node_id
    AND other.knowledge_item_id <> candidate.knowledge_item_id
JOIN knowledge_item AS item
    ON item.item_id = other.knowledge_item_id
    AND item.active_version_tag = other.version_tag
WHERE candidate.knowledge_item_id = %(item_id)s
    AND candidate.version_tag = %(version_tag)s
    AND 1 - (candidate.embedding <=> other.embedding) >= %(overlap_from_similarity)s
GROUP BY candidate.chunk_id, other.knowledge_item_id, other.version_tag
"""


class PgVectorDuplicateReporter:
    """Finds close chunks in `rag_chunk_index` and hands them to Knowledge Management.

    Only the active chunks of other items owned by the same Node are compared,
    as in the lexical check. The decision is Knowledge Management's: this class
    only measures.
    """

    def __init__(
        self,
        database: PostgresDatabase,
        check_embedding_duplicates: CheckEmbeddingDuplicatesHandler,
        *,
        overlap_from_similarity: float,
    ) -> None:
        """Create the reporter.

        Args:
            database: The shared connection pool.
            check_embedding_duplicates: The Knowledge Management use case that flags.
            overlap_from_similarity: Cosine similarity, from 0 to 1, below which a
                pair of chunks is not reported (`EMBEDDING_OVERLAP_FROM_SIMILARITY`).
        """
        self._database = database
        self._check_embedding_duplicates = check_embedding_duplicates
        self._overlap_from_similarity = overlap_from_similarity

    def report(self, knowledge_item_id: str, version_tag: str) -> None:
        """Compare the version's stored embeddings with the active chunks of other items.

        Nothing is reported for a version with no indexed chunks.

        Raises:
            VectorIndexUnavailableError: The index could not be read.
        """
        command = self.measure(knowledge_item_id, version_tag)
        if command is None:
            _log.debug(
                "embedding_duplicates_skipped", item_id=knowledge_item_id, version_tag=version_tag
            )
            return
        self._check_embedding_duplicates(command)

    def measure(self, knowledge_item_id: str, version_tag: str) -> CheckEmbeddingDuplicates | None:
        """Return the command the version's similarities give, or None if it has no chunks.

        Raises:
            VectorIndexUnavailableError: The index could not be read.
        """
        parameters = {
            "item_id": knowledge_item_id,
            "version_tag": version_tag,
            "overlap_from_similarity": self._overlap_from_similarity,
        }
        with self._database.transaction("find_embedding_duplicates") as connection:
            candidates = connection.execute(_CANDIDATE_CHUNKS, parameters).fetchall()
            close = connection.execute(_CLOSE_CHUNKS, parameters).fetchall() if candidates else []
        if not candidates:
            return None

        position_by_chunk_id = {row["chunk_id"]: index for index, row in enumerate(candidates)}
        similarities_by_version: defaultdict[tuple[str, str], list[float]] = defaultdict(
            lambda: [0.0] * len(candidates)
        )
        for row in close:
            similarities = similarities_by_version[
                (row["existing_item_id"], row["existing_version_tag"])
            ]
            similarities[position_by_chunk_id[row["chunk_id"]]] = float(row["similarity"])

        owner_node_id = NodeIdentifier(candidates[0]["owner_node_id"])
        return CheckEmbeddingDuplicates(
            item_id=knowledge_item_id,
            version_tag=VersionTag(version_tag),
            owner_node_id=owner_node_id,
            similarities=tuple(
                EmbeddingSimilarity(
                    existing_item_id=existing_item_id,
                    existing_version_tag=VersionTag(existing_version_tag),
                    # Same Node by the SQL join, so the candidate's owner is theirs too.
                    existing_owner_node_id=owner_node_id,
                    chunk_similarities=tuple(similarities),
                )
                for (existing_item_id, existing_version_tag), similarities in sorted(
                    similarities_by_version.items()
                )
            ),
        )
