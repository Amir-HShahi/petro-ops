import pytest
from tests.fakes.knowledge import InMemoryEventPublisher
from tests.fakes.rag import (
    FakeChunkSource,
    FakeClock,
    FakeDuplicateReporter,
    FakeEmbedder,
    InMemoryVectorIndex,
)

from offline_rag.rag.application.commands import IndexKnowledgeChunks
from offline_rag.rag.application.index_knowledge_chunks import IndexKnowledgeChunksHandler
from offline_rag.rag.domain.chunk_to_index import ChunkToIndex
from offline_rag.rag.domain.events import KnowledgeChunksIndexed
from offline_rag.rag.infrastructure.errors import (
    EmbeddingUnavailableError,
    VectorIndexUnavailableError,
)
from offline_rag.shared_kernel.confidentiality_level import ConfidentialityLevel
from offline_rag.shared_kernel.node_identifier import NodeIdentifier

ITEM = "ki-1"
VERSION = "v1"
COMMAND = IndexKnowledgeChunks(knowledge_item_id=ITEM, version_tag=VERSION)


def chunk(order: int, *, chunk_id: str | None = None, version: str = VERSION) -> ChunkToIndex:
    return ChunkToIndex(
        chunk_id=chunk_id or f"{ITEM}-{version}-{order}",
        knowledge_item_id=ITEM,
        version_tag=version,
        order=order,
        text=f"pump P-101 maintenance step {order}",
        token_count=6,
        owner_node_id=NodeIdentifier("platform_sp12"),
        confidentiality=ConfidentialityLevel.INTERNAL,
    )


@pytest.fixture
def source() -> FakeChunkSource:
    return FakeChunkSource([chunk(order) for order in range(5)])


@pytest.fixture
def embedder() -> FakeEmbedder:
    return FakeEmbedder()


@pytest.fixture
def index() -> InMemoryVectorIndex:
    return InMemoryVectorIndex()


@pytest.fixture
def publisher() -> InMemoryEventPublisher:
    return InMemoryEventPublisher()


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def handler(
    source: FakeChunkSource,
    embedder: FakeEmbedder,
    index: InMemoryVectorIndex,
    clock: FakeClock,
    publisher: InMemoryEventPublisher,
) -> IndexKnowledgeChunksHandler:
    return IndexKnowledgeChunksHandler(
        chunk_source=source,
        embedder=embedder,
        vector_index=index,
        clock=clock,
        event_publisher=publisher,
        batch_size=2,
    )


def test_index_stores_every_chunk_when_the_version_has_chunks(
    handler: IndexKnowledgeChunksHandler, index: InMemoryVectorIndex
) -> None:
    count = handler.index(COMMAND)

    assert count == 5
    assert index.indexed_chunk_count(ITEM, VERSION) == 5
    assert sorted(index.rows) == [f"{ITEM}-{VERSION}-{order}" for order in range(5)]


def test_index_embeds_in_batches_when_chunks_exceed_the_batch_size(
    handler: IndexKnowledgeChunksHandler, embedder: FakeEmbedder
) -> None:
    handler.index(COMMAND)

    assert [len(batch) for batch in embedder.embedded_batches] == [2, 2, 1]
    assert [c.order for batch in embedder.embedded_batches for c in batch] == [0, 1, 2, 3, 4]


def test_index_publishes_knowledge_chunks_indexed_when_it_succeeds(
    handler: IndexKnowledgeChunksHandler, publisher: InMemoryEventPublisher, clock: FakeClock
) -> None:
    handler.index(COMMAND)

    assert publisher.events == [
        KnowledgeChunksIndexed(
            occurred_at=clock.now(), knowledge_item_id=ITEM, version_tag=VERSION, chunk_count=5
        )
    ]


def test_index_does_nothing_when_the_version_has_no_chunks(
    handler: IndexKnowledgeChunksHandler,
    embedder: FakeEmbedder,
    index: InMemoryVectorIndex,
    publisher: InMemoryEventPublisher,
) -> None:
    count = handler.index(IndexKnowledgeChunks(knowledge_item_id="unknown", version_tag="v9"))

    assert count == 0
    assert embedder.embedded_batches == []
    assert index.rows == {}
    assert publisher.events == []


def test_index_gives_the_same_index_when_run_twice_on_the_same_version(
    handler: IndexKnowledgeChunksHandler, index: InMemoryVectorIndex
) -> None:
    handler.index(COMMAND)
    first = dict(index.rows)

    handler.index(COMMAND)

    assert index.rows == first


def test_index_removes_stale_chunks_when_the_version_was_chunked_again(
    handler: IndexKnowledgeChunksHandler, source: FakeChunkSource, index: InMemoryVectorIndex
) -> None:
    handler.index(COMMAND)
    source.chunks = [chunk(0, chunk_id="rechunked-0"), chunk(1, chunk_id="rechunked-1")]

    handler.index(COMMAND)

    assert sorted(index.rows) == ["rechunked-0", "rechunked-1"]


def test_index_keeps_other_versions_when_one_version_is_reindexed(
    handler: IndexKnowledgeChunksHandler, source: FakeChunkSource, index: InMemoryVectorIndex
) -> None:
    source.chunks.append(chunk(0, version="v2"))
    handler.index(IndexKnowledgeChunks(knowledge_item_id=ITEM, version_tag="v2"))

    handler.index(COMMAND)

    assert index.indexed_chunk_count(ITEM, "v2") == 1


def test_index_raises_when_the_chunk_source_is_down(
    handler: IndexKnowledgeChunksHandler,
    source: FakeChunkSource,
    publisher: InMemoryEventPublisher,
) -> None:
    source.fail_with(VectorIndexUnavailableError("read_chunks"))

    with pytest.raises(VectorIndexUnavailableError):
        handler.index(COMMAND)
    assert publisher.events == []


def test_index_keeps_the_previous_chunks_when_the_embedder_is_down(
    handler: IndexKnowledgeChunksHandler,
    embedder: FakeEmbedder,
    index: InMemoryVectorIndex,
    publisher: InMemoryEventPublisher,
) -> None:
    handler.index(COMMAND)
    publisher.events.clear()
    embedder.fail_with(EmbeddingUnavailableError("embeddinggemma:300m"))

    with pytest.raises(EmbeddingUnavailableError):
        handler.index(COMMAND)
    assert index.indexed_chunk_count(ITEM, VERSION) == 5
    assert publisher.events == []


def test_index_raises_when_the_vector_index_is_down(
    handler: IndexKnowledgeChunksHandler,
    index: InMemoryVectorIndex,
    publisher: InMemoryEventPublisher,
) -> None:
    index.fail_with(VectorIndexUnavailableError("index"))

    with pytest.raises(VectorIndexUnavailableError):
        handler.index(COMMAND)
    assert publisher.events == []


@pytest.mark.parametrize("batch_size", [0, -1])
def test_handler_is_rejected_when_the_batch_size_is_below_one(
    source: FakeChunkSource,
    embedder: FakeEmbedder,
    index: InMemoryVectorIndex,
    clock: FakeClock,
    publisher: InMemoryEventPublisher,
    batch_size: int,
) -> None:
    with pytest.raises(ValueError, match="batch_size"):
        IndexKnowledgeChunksHandler(
            chunk_source=source,
            embedder=embedder,
            vector_index=index,
            clock=clock,
            event_publisher=publisher,
            batch_size=batch_size,
        )


@pytest.fixture
def reporter() -> FakeDuplicateReporter:
    return FakeDuplicateReporter()


def reporting_handler(
    source: FakeChunkSource,
    embedder: FakeEmbedder,
    index: InMemoryVectorIndex,
    clock: FakeClock,
    publisher: InMemoryEventPublisher,
    reporter: FakeDuplicateReporter,
) -> IndexKnowledgeChunksHandler:
    return IndexKnowledgeChunksHandler(
        chunk_source=source,
        embedder=embedder,
        vector_index=index,
        clock=clock,
        event_publisher=publisher,
        batch_size=2,
        duplicate_reporter=reporter,
    )


def test_index_reports_the_version_for_duplicates_when_it_succeeds(
    source: FakeChunkSource,
    embedder: FakeEmbedder,
    index: InMemoryVectorIndex,
    clock: FakeClock,
    publisher: InMemoryEventPublisher,
    reporter: FakeDuplicateReporter,
) -> None:
    handler = reporting_handler(source, embedder, index, clock, publisher, reporter)

    handler.index(COMMAND)

    assert reporter.reported == [(ITEM, VERSION)]


def test_index_reports_nothing_when_the_version_has_no_chunks(
    embedder: FakeEmbedder,
    index: InMemoryVectorIndex,
    clock: FakeClock,
    publisher: InMemoryEventPublisher,
    reporter: FakeDuplicateReporter,
) -> None:
    handler = reporting_handler(FakeChunkSource([]), embedder, index, clock, publisher, reporter)

    handler.index(COMMAND)

    assert reporter.reported == []


def test_index_reports_nothing_when_the_embedder_is_down(
    source: FakeChunkSource,
    embedder: FakeEmbedder,
    index: InMemoryVectorIndex,
    clock: FakeClock,
    publisher: InMemoryEventPublisher,
    reporter: FakeDuplicateReporter,
) -> None:
    handler = reporting_handler(source, embedder, index, clock, publisher, reporter)
    embedder.fail_with(EmbeddingUnavailableError("embeddinggemma:300m"))

    with pytest.raises(EmbeddingUnavailableError):
        handler.index(COMMAND)
    assert reporter.reported == []


def test_index_keeps_the_stored_chunks_when_the_duplicate_report_fails(
    source: FakeChunkSource,
    embedder: FakeEmbedder,
    index: InMemoryVectorIndex,
    clock: FakeClock,
    publisher: InMemoryEventPublisher,
    reporter: FakeDuplicateReporter,
) -> None:
    handler = reporting_handler(source, embedder, index, clock, publisher, reporter)
    reporter.fail_with(VectorIndexUnavailableError("report_duplicates"))

    with pytest.raises(VectorIndexUnavailableError):
        handler.index(COMMAND)
    assert index.indexed_chunk_count(ITEM, VERSION) == 5
