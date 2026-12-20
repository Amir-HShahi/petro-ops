from datetime import UTC, datetime

import pytest
from tests.fakes.knowledge import (
    FakeIngestionQueueMonitor,
    FakeNodeDirectory,
    InMemoryEventPublisher,
    InMemoryExtractedContentRepository,
    InMemoryKnowledgeChunkRepository,
    InMemoryKnowledgeIngestionRepository,
    InMemoryKnowledgeItemRepository,
    InMemoryOutbox,
)
from tests.fakes.rag import FakeChunkSource, FakeClock, FakeEmbedder, InMemoryVectorIndex

from offline_rag.knowledge.application.commands import RunIngestionStep
from offline_rag.knowledge.application.knowledge_ingestion_queries import (
    KnowledgeIngestionQueries,
)
from offline_rag.knowledge.application.ports import IngestionLane
from offline_rag.knowledge.application.run_ingestion_step import IngestionStepOutcome
from offline_rag.knowledge.domain.knowledge_ingestion import KnowledgeIngestion
from offline_rag.knowledge.domain.version_tag import VersionTag
from offline_rag.rag.application.index_knowledge_chunks import IndexKnowledgeChunksHandler
from offline_rag.rag.domain.chunk_to_index import ChunkToIndex
from offline_rag.rag.domain.errors import QuestionEmptyError
from offline_rag.rag.infrastructure.errors import (
    EmbeddingUnavailableError,
    KnowledgeUnavailableError,
)
from offline_rag.rag.interface.indexing_worker import IndexingStep, IndexingWorker, RunStep
from offline_rag.shared_kernel.confidentiality_level import ConfidentialityLevel
from offline_rag.shared_kernel.node_identifier import NodeIdentifier

NOW = datetime(2026, 12, 2, 9, 0, tzinfo=UTC)
MAX_ATTEMPTS = 3


def _command(ingestion_id: str = "ing-1", attempt: int = 1) -> RunIngestionStep:
    return RunIngestionStep(ingestion_id=ingestion_id, lane=IngestionLane.INDEXING, attempt=attempt)


def _chunk(order: int) -> ChunkToIndex:
    return ChunkToIndex(
        chunk_id=f"ki-1/v2/{order}",
        knowledge_item_id="ki-1",
        version_tag="v2",
        order=order,
        text=f"Riser R-3 wall loss, part {order}.",
        token_count=7,
        owner_node_id=NodeIdentifier("sp12_inspection_team"),
        confidentiality=ConfidentialityLevel.INTERNAL,
    )


@pytest.fixture
def queries() -> KnowledgeIngestionQueries:
    items = InMemoryKnowledgeItemRepository()
    ingestions = InMemoryKnowledgeIngestionRepository(items)
    ingestions.ingestions["ing-1"] = KnowledgeIngestion.queue(
        ingestion_id="ing-1", item_id="ki-1", version_tag=VersionTag("v2"), queued_at=NOW
    )
    return KnowledgeIngestionQueries(
        ingestion_repository=ingestions,
        repository=items,
        extracted_content_repository=InMemoryExtractedContentRepository(),
        chunk_repository=InMemoryKnowledgeChunkRepository(items),
        duplicate_flag_repository=ingestions.flag_repository,
        outbox=InMemoryOutbox(ingestions),
        node_directory=FakeNodeDirectory([]),
        queue_monitor=FakeIngestionQueueMonitor([]),
    )


@pytest.fixture
def source() -> FakeChunkSource:
    return FakeChunkSource([_chunk(0), _chunk(1)])


@pytest.fixture
def index() -> InMemoryVectorIndex:
    return InMemoryVectorIndex()


@pytest.fixture
def step(
    queries: KnowledgeIngestionQueries, source: FakeChunkSource, index: InMemoryVectorIndex
) -> IndexingStep:
    return IndexingStep(
        ingestion_queries=queries,
        index_handler=IndexKnowledgeChunksHandler(
            chunk_source=source,
            embedder=FakeEmbedder(),
            vector_index=index,
            clock=FakeClock(),
            event_publisher=InMemoryEventPublisher(),
            batch_size=16,
        ),
        max_attempts=MAX_ATTEMPTS,
    )


def test_version_of_the_ingestion_is_indexed_and_message_acked_when_it_runs(
    step: IndexingStep, index: InMemoryVectorIndex
):
    outcome = step.run(_command())

    assert outcome == IngestionStepOutcome.DONE
    assert index.indexed_chunk_count("ki-1", "v2") == 2


def test_message_is_acked_without_indexing_when_the_ingestion_does_not_exist(
    step: IndexingStep, index: InMemoryVectorIndex
):
    outcome = step.run(_command("ing-404"))

    assert outcome == IngestionStepOutcome.DONE
    assert index.indexed_chunk_count("ki-1", "v2") == 0


@pytest.mark.parametrize(
    "error", [KnowledgeUnavailableError(), EmbeddingUnavailableError("embeddinggemma:300m")]
)
def test_message_is_retried_when_a_service_is_down_and_attempts_remain(
    step: IndexingStep, source: FakeChunkSource, error: Exception
):
    source.fail_with(error)

    assert step.run(_command(attempt=MAX_ATTEMPTS - 1)) == IngestionStepOutcome.RETRY


def test_message_is_dead_lettered_when_a_service_is_down_on_the_last_attempt(
    step: IndexingStep, source: FakeChunkSource
):
    source.fail_with(KnowledgeUnavailableError())

    assert step.run(_command(attempt=MAX_ATTEMPTS)) == IngestionStepOutcome.GIVE_UP


@pytest.mark.parametrize("error", [QuestionEmptyError(), KeyError("bug")])
def test_message_is_dead_lettered_without_raising_when_a_retry_cannot_help(
    step: IndexingStep, source: FakeChunkSource, error: Exception
):
    source.fail_with(error)

    assert step.run(_command()) == IngestionStepOutcome.GIVE_UP


class _FakeConsumer:
    """Plays a script of broker sessions; each raises its error or stops the worker."""

    def __init__(self, sessions: list[Exception | None]) -> None:
        self.sessions = sessions
        self.worker: IndexingWorker | None = None
        self.runs = 0
        self.stops = 0

    def run(self, run_step: RunStep) -> None:
        self.runs += 1
        session = self.sessions.pop(0)
        if session is not None:
            raise session
        assert self.worker is not None
        self.worker.stop()

    def stop(self) -> None:
        self.stops += 1


def _worker(consumer: _FakeConsumer, step: IndexingStep, sleeps: list[float]) -> IndexingWorker:
    worker = IndexingWorker(
        consumer=consumer, indexing_step=step, retry_delay_s=30, sleep=sleeps.append
    )
    consumer.worker = worker
    return worker


def test_worker_reconnects_after_a_delay_when_the_broker_drops(step: IndexingStep):
    consumer = _FakeConsumer([KnowledgeUnavailableError(), None])
    sleeps: list[float] = []

    _worker(consumer, step, sleeps).run()

    assert (consumer.runs, sleeps, consumer.stops) == (2, [30], 1)


def test_worker_stops_without_reconnecting_when_stopped_while_the_broker_drops(
    step: IndexingStep,
):
    consumer = _FakeConsumer([KnowledgeUnavailableError()])
    sleeps: list[float] = []
    worker = _worker(consumer, step, sleeps)
    worker.stop()

    worker.run()

    assert (consumer.runs, sleeps) == (0, [])
