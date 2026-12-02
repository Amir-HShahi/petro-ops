"""In-memory fakes of the RAG Core ports, for unit tests.

Every fake has `fail_with(error)`. After it, each port call raises that error
(an infrastructure error from `offline_rag.rag.infrastructure.errors`), so
handler tests can check how a use case reacts to a port that is down.
"""

import hashlib
import math
import re
from collections.abc import Iterable, Sequence
from dataclasses import replace
from datetime import UTC, datetime

from tests.fakes.knowledge import InMemoryEventPublisher

from offline_rag.rag.application.errors import NodeNotFoundError
from offline_rag.rag.domain.chunk_to_index import ChunkToIndex, Embedding
from offline_rag.rag.domain.context_assembly import AssembledContext
from offline_rag.rag.domain.grounded_answer import GroundedAnswer
from offline_rag.rag.domain.metadata_filter import MetadataFilter
from offline_rag.rag.domain.retrieval_query import RetrievalQuery
from offline_rag.rag.domain.retrieval_scope import RetrievalScope
from offline_rag.rag.domain.retrieved_chunk import RetrievedChunk, SimilarityScore
from offline_rag.shared_kernel.confidentiality_level import ConfidentialityLevel
from offline_rag.shared_kernel.node_identifier import NodeIdentifier

__all__ = ["InMemoryEventPublisher"]

_WORD = re.compile(r"\w+")


class _CanFail:
    def __init__(self) -> None:
        self._error: Exception | None = None

    def fail_with(self, error: Exception | None) -> None:
        """Make every later call raise `error`. Pass None to work again."""
        self._error = error

    def _check(self) -> None:
        if self._error is not None:
            raise self._error


def _words(text: str) -> set[str]:
    return set(_WORD.findall(text.casefold()))


class FakeEmbedder(_CanFail):
    """Gives every text a small vector made from its words, so equal texts match best."""

    dimension = 8

    def __init__(self) -> None:
        super().__init__()
        self.embedded_batches: list[list[ChunkToIndex]] = []
        self.embedded_queries: list[RetrievalQuery] = []

    def embed_documents(self, chunks: Sequence[ChunkToIndex]) -> list[Embedding]:
        self._check()
        self.embedded_batches.append(list(chunks))
        return [self._vector(chunk.text) for chunk in chunks]

    def embed_query(self, query: RetrievalQuery) -> Embedding:
        self._check()
        self.embedded_queries.append(query)
        return self._vector(query.text)

    def _vector(self, text: str) -> Embedding:
        vector = [0.0] * self.dimension
        for word in _words(text):
            digest = hashlib.sha256(word.encode()).digest()
            vector[digest[0] % self.dimension] += 1.0
        return tuple(vector)


def _cosine(left: Embedding, right: Embedding) -> float:
    norm = math.hypot(*left) * math.hypot(*right)
    if norm == 0:
        return 0.0
    return sum(a * b for a, b in zip(left, right, strict=True)) / norm


class InMemoryVectorIndex(_CanFail):
    """Keeps chunks in a dict by id and searches them by cosine and by shared words.

    Args:
        active_versions: Active version tag by KnowledgeItem id. An item that is not
            listed counts as active in every version.
    """

    def __init__(self, active_versions: dict[str, str] | None = None) -> None:
        super().__init__()
        self.active_versions = active_versions or {}
        self.rows: dict[str, tuple[ChunkToIndex, Embedding]] = {}

    def upsert(self, chunks: Sequence[ChunkToIndex], embeddings: Sequence[Embedding]) -> None:
        self._check()
        if len(chunks) != len(embeddings):
            msg = "Each chunk needs exactly one embedding."
            raise ValueError(msg)
        for chunk, embedding in zip(chunks, embeddings, strict=True):
            self.rows[chunk.chunk_id] = (chunk, embedding)

    def search_by_vector(
        self,
        embedding: Embedding,
        *,
        scope: RetrievalScope,
        filters: MetadataFilter,
        limit: int,
    ) -> list[RetrievedChunk]:
        self._check()
        scored = [
            (_cosine(embedding, stored), chunk) for chunk, stored in self._visible(scope, filters)
        ]
        return self._ranked(scored, limit)

    def search_by_keyword(
        self,
        query: RetrievalQuery,
        *,
        scope: RetrievalScope,
        filters: MetadataFilter,
        limit: int,
    ) -> list[RetrievedChunk]:
        self._check()
        wanted = _words(query.text)
        scored = [
            (float(len(wanted & _words(chunk.text))), chunk)
            for chunk, _ in self._visible(scope, filters)
        ]
        return self._ranked([pair for pair in scored if pair[0] > 0], limit)

    def delete_item_version(self, knowledge_item_id: str, version_tag: str) -> None:
        self._check()
        self.rows = {
            chunk_id: row
            for chunk_id, row in self.rows.items()
            if (row[0].knowledge_item_id, row[0].version_tag) != (knowledge_item_id, version_tag)
        }

    def indexed_chunk_count(self, knowledge_item_id: str, version_tag: str) -> int:
        self._check()
        return sum(
            1
            for chunk, _ in self.rows.values()
            if (chunk.knowledge_item_id, chunk.version_tag) == (knowledge_item_id, version_tag)
        )

    def indexed_chunk_total(self) -> int:
        self._check()
        return sum(
            1
            for chunk, _ in self.rows.values()
            if self.active_versions.get(chunk.knowledge_item_id, chunk.version_tag)
            == chunk.version_tag
        )

    def _visible(
        self, scope: RetrievalScope, filters: MetadataFilter
    ) -> list[tuple[ChunkToIndex, Embedding]]:
        return [
            (chunk, embedding)
            for chunk, embedding in self.rows.values()
            if self.active_versions.get(chunk.knowledge_item_id, chunk.version_tag)
            == chunk.version_tag
            and scope.allows(
                owner_node_id=chunk.owner_node_id, confidentiality=chunk.confidentiality
            )
            and filters.matches(
                document_type=chunk.document_type,
                document_date=chunk.document_date,
                metadata=chunk.metadata_by_name,
            )
        ]

    @staticmethod
    def _ranked(scored: Iterable[tuple[float, ChunkToIndex]], limit: int) -> list[RetrievedChunk]:
        ordered = sorted(scored, key=lambda pair: (-pair[0], pair[1].chunk_id))[:limit]
        return [
            RetrievedChunk(
                chunk_id=chunk.chunk_id,
                knowledge_item_id=chunk.knowledge_item_id,
                version_tag=chunk.version_tag,
                order=chunk.order,
                page_or_section=chunk.page_or_section,
                text=chunk.text,
                token_count=chunk.token_count,
                score=SimilarityScore(score),
            )
            for score, chunk in ordered
        ]


class FakeDuplicateReporter(_CanFail):
    """Remembers which versions it was asked to report on."""

    def __init__(self) -> None:
        super().__init__()
        self.reported: list[tuple[str, str]] = []

    def report(self, knowledge_item_id: str, version_tag: str) -> None:
        self._check()
        self.reported.append((knowledge_item_id, version_tag))


class FakeChunkSource(_CanFail):
    """Returns the chunks it was given, grouped by item and version."""

    def __init__(
        self,
        chunks: Iterable[ChunkToIndex] = (),
        active_versions: Iterable[tuple[str, str]] = (),
    ) -> None:
        super().__init__()
        self.chunks = list(chunks)
        self._active_versions = list(active_versions)

    def chunks_of(self, knowledge_item_id: str, version_tag: str) -> list[ChunkToIndex]:
        self._check()
        return sorted(
            (
                chunk
                for chunk in self.chunks
                if (chunk.knowledge_item_id, chunk.version_tag) == (knowledge_item_id, version_tag)
            ),
            key=lambda chunk: chunk.order,
        )

    def active_versions(self) -> list[tuple[str, str]]:
        self._check()
        return list(self._active_versions)


class FakeNodeHierarchy(_CanFail):
    """Knows the Nodes and edges it was given."""

    def __init__(
        self,
        confidentiality_by_node: dict[NodeIdentifier, ConfidentialityLevel] | None = None,
        edges: Iterable[tuple[NodeIdentifier, NodeIdentifier]] = (),
    ) -> None:
        super().__init__()
        self.confidentiality_by_node = confidentiality_by_node or {}
        self.edges = list(edges)

    def confidentiality_of(self, node_id: NodeIdentifier) -> ConfidentialityLevel:
        self._check()
        level = self.confidentiality_by_node.get(node_id)
        if level is None:
            raise NodeNotFoundError(node_id.value)
        return level

    def hierarchy_edges(self) -> list[tuple[NodeIdentifier, NodeIdentifier]]:
        self._check()
        return list(self.edges)


class FakeReranker(_CanFail):
    """Puts chunks in the order of a score by chunk id, or reverses them without one."""

    def __init__(self, score_by_chunk_id: dict[str, float] | None = None) -> None:
        super().__init__()
        self.score_by_chunk_id = score_by_chunk_id
        self.calls: list[tuple[RetrievalQuery, list[RetrievedChunk]]] = []

    def rerank(
        self, query: RetrievalQuery, chunks: Sequence[RetrievedChunk]
    ) -> list[RetrievedChunk]:
        self._check()
        self.calls.append((query, list(chunks)))
        if self.score_by_chunk_id is None:
            return list(reversed(chunks))
        scores = self.score_by_chunk_id
        return sorted(chunks, key=lambda chunk: -scores.get(chunk.chunk_id, 0.0))


class FakeAnswerGenerator(_CanFail):
    """Returns the answer it was given, and remembers what it was asked."""

    def __init__(self, answer: GroundedAnswer) -> None:
        super().__init__()
        self.answer = answer
        self.calls: list[tuple[NodeIdentifier, RetrievalQuery, AssembledContext]] = []

    def generate(
        self, *, node_id: NodeIdentifier, query: RetrievalQuery, context: AssembledContext
    ) -> GroundedAnswer:
        self._check()
        self.calls.append((node_id, query, context))
        return replace(self.answer, retrieved_chunk_count=0)


class FakeClock(_CanFail):
    """Always returns the same time."""

    def __init__(self, now: datetime = datetime(2026, 12, 2, 9, 0, tzinfo=UTC)) -> None:
        super().__init__()
        self._now = now

    def now(self) -> datetime:
        self._check()
        return self._now
