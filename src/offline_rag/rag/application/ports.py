"""Ports of RAG Core: what its use cases need from the outside."""

from collections.abc import Sequence
from datetime import datetime
from typing import Protocol

from offline_rag.rag.domain.chunk_to_index import ChunkToIndex, Embedding
from offline_rag.rag.domain.context_assembly import AssembledContext
from offline_rag.rag.domain.grounded_answer import GroundedAnswer
from offline_rag.rag.domain.metadata_filter import MetadataFilter
from offline_rag.rag.domain.retrieval_query import RetrievalQuery
from offline_rag.rag.domain.retrieval_scope import RetrievalScope
from offline_rag.rag.domain.retrieved_chunk import RetrievedChunk
from offline_rag.shared_kernel.confidentiality_level import ConfidentialityLevel
from offline_rag.shared_kernel.domain_event import DomainEvent
from offline_rag.shared_kernel.node_identifier import NodeIdentifier


class Embedder(Protocol):
    """Turns text into vectors with the local embedding model (ADR 0001)."""

    def embed_documents(self, chunks: Sequence[ChunkToIndex]) -> list[Embedding]:
        """Return one embedding per chunk, in the same order.

        The adapter decides how a chunk is written for the model, such as adding
        its heading path.

        Raises:
            EmbeddingUnavailableError: The model did not answer.
        """
        ...

    def embed_query(self, query: RetrievalQuery) -> Embedding:
        """Return the embedding of a question.

        Raises:
            EmbeddingUnavailableError: The model did not answer.
        """
        ...


class VectorIndex(Protocol):
    """Stores chunk embeddings and searches them (ADR 0014).

    Both searches return only chunks of each item's active version, that are
    inside the scope and pass the filter. How the active version is found is up to
    the adapter. Every method may raise `VectorIndexUnavailableError`.
    """

    def upsert(self, chunks: Sequence[ChunkToIndex], embeddings: Sequence[Embedding]) -> None:
        """Store chunks with their embeddings, replacing a chunk that has the same id.

        Args:
            chunks: The chunks, which carry the item metadata the searches filter on.
            embeddings: One embedding per chunk, in the same order.
        """
        ...

    def search_by_vector(
        self,
        embedding: Embedding,
        *,
        scope: RetrievalScope,
        filters: MetadataFilter,
        limit: int,
    ) -> list[RetrievedChunk]:
        """Return up to `limit` chunks nearest to the embedding, best first."""
        ...

    def search_by_keyword(
        self,
        query: RetrievalQuery,
        *,
        scope: RetrievalScope,
        filters: MetadataFilter,
        limit: int,
    ) -> list[RetrievedChunk]:
        """Return up to `limit` chunks that best match the words of the query, best first."""
        ...

    def delete_item_version(self, knowledge_item_id: str, version_tag: str) -> None:
        """Remove every chunk of one version of an item. Nothing happens when there are none."""
        ...

    def indexed_chunk_count(self, knowledge_item_id: str, version_tag: str) -> int:
        """Return how many chunks of this version are stored, active or not."""
        ...

    def indexed_chunk_total(self) -> int:
        """Return how many chunks of every item's active version are stored."""
        ...


class DuplicateReporter(Protocol):
    """Tells Knowledge Management which other items an indexed version repeats (F10, ADR 0010)."""

    def report(self, knowledge_item_id: str, version_tag: str) -> None:
        """Compare the version's stored embeddings with the active chunks of other items.

        Raises:
            VectorIndexUnavailableError: The index could not be read.
        """
        ...


class ChunkSource(Protocol):
    """Reads the chunks of a KnowledgeItem version from Knowledge Management."""

    def chunks_of(self, knowledge_item_id: str, version_tag: str) -> list[ChunkToIndex]:
        """Return the chunks of the version in order, each with its item metadata.

        The list is empty when the item or its version has no chunks.
        """
        ...

    def active_versions(self) -> list[tuple[str, str]]:
        """Return `(knowledge_item_id, version_tag)` of every item's active version.

        Used to backfill the index.
        """
        ...


class NodeHierarchy(Protocol):
    """Reads the Node registry of Organizational Hierarchy."""

    def confidentiality_of(self, node_id: NodeIdentifier) -> ConfidentialityLevel:
        """Return the confidentiality limit of the Node.

        Raises:
            NodeNotFoundError: No Node has this id.
        """
        ...

    def hierarchy_edges(self) -> list[tuple[NodeIdentifier, NodeIdentifier]]:
        """Return `(parent, child)` for every Node that has a parent."""
        ...


class Reranker(Protocol):
    """Reorders chunks by reading them with the question (ADR 0017)."""

    def rerank(
        self, query: RetrievalQuery, chunks: Sequence[RetrievedChunk]
    ) -> list[RetrievedChunk]:
        """Return the same chunks, best first.

        Raises:
            RerankerUnavailableError: The model could not run.
        """
        ...


class AnswerGenerator(Protocol):
    """Asks the local LLM for a grounded answer."""

    def generate(
        self, *, node_id: NodeIdentifier, query: RetrievalQuery, context: AssembledContext
    ) -> GroundedAnswer:
        """Render the question answering prompt and return the parsed answer.

        The answer's `retrieved_chunk_count` is left at 0 for the caller to set.

        Raises:
            LlmUnavailableError: The model did not answer.
            AnswerMalformedError: No attempt gave the JSON the prompt asks for.
        """
        ...


class Clock(Protocol):
    """Tells the current time."""

    def now(self) -> datetime:
        """Return the current time, timezone-aware."""
        ...


class EventPublisher(Protocol):
    """Hands domain events to whoever reacts to them."""

    def publish(self, events: Sequence[DomainEvent]) -> None:
        """Publish the events in order."""
        ...
