"""Use case: embed and store the chunks of a KnowledgeItem version for retrieval."""

import structlog

from offline_rag.rag.application.commands import IndexKnowledgeChunks
from offline_rag.rag.application.ports import (
    ChunkSource,
    Clock,
    DuplicateReporter,
    Embedder,
    EventPublisher,
    VectorIndex,
)
from offline_rag.rag.domain.chunk_to_index import Embedding
from offline_rag.rag.domain.events import KnowledgeChunksIndexed

log = structlog.get_logger()


class IndexKnowledgeChunksHandler:
    """Embeds the chunks of one version in batches and stores them in the index.

    Re-running it for the same version gives the same index: the version's stored
    chunks are removed before the new ones are written. Upserting by chunk id alone
    would keep chunks that a new chunking of the version no longer has.
    """

    def __init__(
        self,
        *,
        chunk_source: ChunkSource,
        embedder: Embedder,
        vector_index: VectorIndex,
        clock: Clock,
        event_publisher: EventPublisher,
        batch_size: int,
        duplicate_reporter: DuplicateReporter | None = None,
    ) -> None:
        """Create the handler.

        Args:
            chunk_source: Where the chunks are read from.
            embedder: The embedding model.
            vector_index: Where the chunks are stored.
            clock: Gives the time of the event.
            event_publisher: Receives `KnowledgeChunksIndexed`.
            batch_size: Chunks per embedding request, as `EMBEDDING_BATCH_SIZE`.
            duplicate_reporter: Told about each indexed version, so Knowledge
                Management can flag near duplicates (F10). None skips the check.

        Raises:
            ValueError: `batch_size` is below 1.
        """
        if batch_size < 1:
            msg = f"batch_size must be at least 1, got {batch_size}."
            raise ValueError(msg)
        self._chunk_source = chunk_source
        self._embedder = embedder
        self._vector_index = vector_index
        self._clock = clock
        self._event_publisher = event_publisher
        self._batch_size = batch_size
        self._duplicate_reporter = duplicate_reporter

    def index(self, command: IndexKnowledgeChunks) -> int:
        """Index the version's chunks and return how many were stored.

        A version without chunks leaves the index untouched, returns 0,
        publishes no event and reports no duplicates.

        Raises:
            VectorIndexUnavailableError: The duplicate check could not read the index.
                The version is already indexed, so running again is safe.
        """
        chunks = self._chunk_source.chunks_of(command.knowledge_item_id, command.version_tag)
        if not chunks:
            log.info(
                "knowledge_chunks_index_skipped",
                knowledge_item_id=command.knowledge_item_id,
                version_tag=command.version_tag,
                chunks=0,
            )
            return 0

        # Embed everything before touching the index, so an embedding failure
        # leaves the version's previous chunks searchable.
        embeddings: list[Embedding] = []
        for start in range(0, len(chunks), self._batch_size):
            embeddings.extend(
                self._embedder.embed_documents(chunks[start : start + self._batch_size])
            )

        self._vector_index.delete_item_version(command.knowledge_item_id, command.version_tag)
        self._vector_index.upsert(chunks, embeddings)
        self._event_publisher.publish(
            [
                KnowledgeChunksIndexed(
                    occurred_at=self._clock.now(),
                    knowledge_item_id=command.knowledge_item_id,
                    version_tag=command.version_tag,
                    chunk_count=len(chunks),
                )
            ]
        )
        log.info(
            "knowledge_chunks_indexed",
            knowledge_item_id=command.knowledge_item_id,
            version_tag=command.version_tag,
            chunks=len(chunks),
            batches=-(-len(chunks) // self._batch_size),
        )
        # The check reads the stored embeddings, so it runs only after the upsert.
        if self._duplicate_reporter is not None:
            self._duplicate_reporter.report(command.knowledge_item_id, command.version_tag)
        return len(chunks)
