import json
import signal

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
from tests.fakes.rag import (
    FakeAnswerGenerator,
    FakeChunkSource,
    FakeClock,
    FakeEmbedder,
    FakeNodeHierarchy,
    InMemoryVectorIndex,
)

from offline_rag.knowledge.application.knowledge_ingestion_queries import (
    KnowledgeIngestionQueries,
)
from offline_rag.rag.application.index_knowledge_chunks import IndexKnowledgeChunksHandler
from offline_rag.rag.application.request_grounded_answer import RequestGroundedAnswerHandler
from offline_rag.rag.domain.chunk_to_index import ChunkToIndex
from offline_rag.rag.domain.grounded_answer import Citation, GroundedAnswer
from offline_rag.rag.infrastructure.errors import EmbeddingUnavailableError
from offline_rag.rag.interface.cli import RagCliHandlers, main
from offline_rag.rag.interface.indexing_worker import IndexingStep, IndexingWorker, RunStep
from offline_rag.settings import Settings
from offline_rag.shared_kernel.confidentiality_level import ConfidentialityLevel
from offline_rag.shared_kernel.node_identifier import NodeIdentifier

PLATFORM = NodeIdentifier("platform_sp12")


def chunk(item: str, version: str = "v1") -> ChunkToIndex:
    return ChunkToIndex(
        chunk_id=f"{item}-{version}",
        knowledge_item_id=item,
        version_tag=version,
        order=0,
        text="pump P-101 maintenance needs a seal check",
        token_count=10,
        page_or_section="p. 1",
        owner_node_id=PLATFORM,
        confidentiality=ConfidentialityLevel.INTERNAL,
    )


class StoppingConsumer:
    """Stops the worker as soon as it starts consuming, as SIGTERM would."""

    def __init__(self) -> None:
        self.worker: IndexingWorker | None = None
        self.runs = 0

    def run(self, run_step: RunStep) -> None:
        self.runs += 1
        assert self.worker is not None
        self.worker.stop()

    def stop(self) -> None:
        pass


def in_memory_ingestion_queries() -> KnowledgeIngestionQueries:
    items = InMemoryKnowledgeItemRepository()
    ingestions = InMemoryKnowledgeIngestionRepository(items)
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


class Cli:
    def __init__(self) -> None:
        self.consumer = StoppingConsumer()
        self.embedder = FakeEmbedder()
        self.index = InMemoryVectorIndex()
        self.source = FakeChunkSource(
            [chunk("ki-1"), chunk("ki-2")], active_versions=[("ki-1", "v1"), ("ki-2", "v1")]
        )
        self.is_closed = False

    def build(self, settings: Settings) -> RagCliHandlers:
        generator = FakeAnswerGenerator(
            GroundedAnswer(
                answer="Check the seal.",
                is_knowledge_sufficient=True,
                missing_information="",
                citations=(
                    Citation(
                        knowledge_item_id="ki-1",
                        version="v1",
                        page_or_section="p. 1",
                        quote="seal check",
                    ),
                ),
            )
        )
        index_chunks = IndexKnowledgeChunksHandler(
            chunk_source=self.source,
            embedder=self.embedder,
            vector_index=self.index,
            event_publisher=InMemoryEventPublisher(),
            clock=FakeClock(),
            batch_size=16,
        )
        return RagCliHandlers(
            request_answer=RequestGroundedAnswerHandler(
                node_hierarchy=FakeNodeHierarchy({PLATFORM: ConfidentialityLevel.INTERNAL}),
                embedder=self.embedder,
                vector_index=self.index,
                answer_generator=generator,
                vector_candidates=10,
                keyword_candidates=10,
                rrf_k=60,
                top_k=8,
                reranker_candidates=20,
                context_max_tokens=1000,
            ),
            index_chunks=index_chunks,
            chunk_source=self.source,
            indexing_worker=lambda: self._worker(index_chunks),
            close=self._close,
        )

    def _worker(self, index_chunks: IndexKnowledgeChunksHandler) -> IndexingWorker:
        worker = IndexingWorker(
            consumer=self.consumer,
            indexing_step=IndexingStep(
                ingestion_queries=in_memory_ingestion_queries(),
                index_handler=index_chunks,
                max_attempts=3,
            ),
            retry_delay_s=1,
        )
        self.consumer.worker = worker
        return worker

    def _close(self) -> None:
        self.is_closed = True


@pytest.fixture
def cli() -> Cli:
    return Cli()


def last_line(stream: str) -> dict:  # type: ignore[type-arg]
    # Unconfigured structlog prints log lines to stdout in tests; the result is the last line.
    return json.loads(stream.splitlines()[-1])  # type: ignore[no-any-return]


def run(cli: Cli, *argv: str) -> int:
    return main(list(argv), build_handlers=cli.build, settings=Settings())


def test_reindex_indexes_every_active_version_then_ask_answers(
    cli: Cli, capsys: pytest.CaptureFixture[str]
):
    assert run(cli, "reindex") == 0
    reindexed = last_line(capsys.readouterr().out)
    assert reindexed["indexed_version_count"] == 2
    assert reindexed["indexed_chunk_count"] == 2

    assert run(cli, "ask", "--node", "platform_sp12", "How is pump P-101 maintained?") == 0
    answer = last_line(capsys.readouterr().out)
    assert answer["answer"] == "Check the seal."
    assert answer["citations"][0]["knowledge_item_id"] == "ki-1"
    assert answer["retrieved_chunk_count"] > 0
    assert cli.is_closed


def test_reindex_item_limits_the_backfill(cli: Cli, capsys: pytest.CaptureFixture[str]):
    assert run(cli, "reindex", "--item", "ki-2") == 0

    indexed = last_line(capsys.readouterr().out)["indexed"]
    assert indexed == [{"knowledge_item_id": "ki-2", "version": "v1", "chunk_count": 1}]


def test_ask_with_filters_that_match_nothing_says_knowledge_is_insufficient(
    cli: Cli, capsys: pytest.CaptureFixture[str]
):
    run(cli, "reindex")
    capsys.readouterr()

    code = run(
        cli, "ask", "--node", "platform_sp12", "--document-type", "PDF", "--metadata", "a=b", "Q?"
    )

    assert code == 0
    assert last_line(capsys.readouterr().out)["is_knowledge_sufficient"] is False


@pytest.mark.parametrize(
    ("argv", "code", "status"),
    [
        (["ask", "--node", "platform_sp12", "  "], "RAG_QUESTION_EMPTY", 422),
        (["ask", "--node", "nowhere", "Q?"], "RAG_NODE_NOT_FOUND", 404),
        (
            ["ask", "--node", "platform_sp12", "--from-date", "soon", "Q?"],
            "RAG_FILTER_INVALID",
            422,
        ),
        (
            ["ask", "--node", "platform_sp12", "--metadata", "noequals", "Q?"],
            "RAG_FILTER_INVALID",
            422,
        ),
    ],
)
def test_failures_print_problem_details_and_exit_1(
    cli: Cli, capsys: pytest.CaptureFixture[str], argv: list[str], code: str, status: int
):
    assert run(cli, *argv) == 1

    problem = last_line(capsys.readouterr().err)
    assert (problem["type"], problem["status"]) == (code, status)
    assert problem["request_id"]
    assert cli.is_closed


def test_infrastructure_failure_is_a_503_problem(cli: Cli, capsys: pytest.CaptureFixture[str]):
    cli.embedder.fail_with(EmbeddingUnavailableError("embeddinggemma"))

    assert run(cli, "ask", "--node", "platform_sp12", "Q?") == 1

    problem = last_line(capsys.readouterr().err)
    assert (problem["type"], problem["status"]) == ("RAG_EMBEDDING_UNAVAILABLE", 503)


def test_unexpected_failure_hides_its_cause(cli: Cli, capsys: pytest.CaptureFixture[str]):
    cli.embedder.fail_with(RuntimeError("secret path /models/x"))

    assert run(cli, "ask", "--node", "platform_sp12", "Q?") == 1

    err = capsys.readouterr().err.splitlines()[-1]
    assert json.loads(err)["type"] == "UNEXPECTED_ERROR"
    assert "secret" not in err


def test_worker_run_consumes_until_stopped_then_closes(
    cli: Cli, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
):
    # The worker installs signal handlers; keep the test process's own.
    monkeypatch.setattr(signal, "signal", lambda *_: None)

    assert run(cli, "worker", "run") == 0

    assert cli.consumer.runs == 1
    assert last_line(capsys.readouterr().out) == {"is_stopped": True}
    assert cli.is_closed


def test_worker_needs_a_subcommand(cli: Cli):
    with pytest.raises(SystemExit):
        run(cli, "worker")
