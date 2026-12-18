from datetime import UTC, datetime

import pytest
from tests.fakes.rag import (
    FakeAnswerGenerator,
    FakeChunkSource,
    FakeClock,
    FakeDuplicateReporter,
    FakeEmbedder,
    FakeNodeHierarchy,
    FakeReranker,
    InMemoryEventPublisher,
    InMemoryVectorIndex,
)

from offline_rag.rag.application.ports import (
    AnswerGenerator,
    ChunkSource,
    Clock,
    DuplicateReporter,
    Embedder,
    EventPublisher,
    NodeHierarchy,
    Reranker,
    VectorIndex,
)
from offline_rag.rag.domain.chunk_to_index import ChunkToIndex
from offline_rag.rag.domain.grounded_answer import GroundedAnswer
from offline_rag.rag.domain.metadata_filter import MetadataFilter
from offline_rag.rag.domain.retrieval_query import RetrievalQuery
from offline_rag.rag.domain.retrieval_scope import RetrievalScope
from offline_rag.rag.infrastructure.errors import EmbeddingUnavailableError
from offline_rag.shared_kernel.confidentiality_level import ConfidentialityLevel
from offline_rag.shared_kernel.node_identifier import NodeIdentifier


def test_each_fake_is_accepted_where_its_port_is_expected() -> None:
    # mypy --strict checks these assignments; the test only needs them to run.
    embedder: Embedder = FakeEmbedder()
    index: VectorIndex = InMemoryVectorIndex()
    source: ChunkSource = FakeChunkSource()
    hierarchy: NodeHierarchy = FakeNodeHierarchy()
    reranker: Reranker = FakeReranker()
    generator: AnswerGenerator = FakeAnswerGenerator(GroundedAnswer.insufficient())
    publisher: EventPublisher = InMemoryEventPublisher()
    clock: Clock = FakeClock(datetime(2026, 1, 1, tzinfo=UTC))
    reporter: DuplicateReporter = FakeDuplicateReporter()

    assert clock.now().year == 2026
    assert [embedder, index, source, hierarchy, reranker, generator, publisher, reporter]


def test_a_failing_fake_raises_the_error_it_was_given() -> None:
    embedder = FakeEmbedder()
    embedder.fail_with(EmbeddingUnavailableError("embeddinggemma:300m"))

    with pytest.raises(EmbeddingUnavailableError):
        embedder.embed_query(RetrievalQuery("pump"))


def test_the_index_hides_old_versions_and_out_of_scope_owners() -> None:
    mine = NodeIdentifier("a")
    other = NodeIdentifier("b")

    def chunk(chunk_id: str, version: str, owner: NodeIdentifier) -> ChunkToIndex:
        return ChunkToIndex(
            chunk_id=chunk_id,
            knowledge_item_id="item",
            version_tag=version,
            order=0,
            text="pump seal leak",
            token_count=3,
            owner_node_id=owner,
            confidentiality=ConfidentialityLevel.PUBLIC,
        )

    chunks = [chunk("c1", "v1", mine), chunk("c2", "v2", mine), chunk("c3", "v2", other)]
    index = InMemoryVectorIndex(active_versions={"item": "v2"})
    embedder = FakeEmbedder()
    index.upsert(chunks, embedder.embed_documents(chunks))
    scope = RetrievalScope(frozenset({mine}), ConfidentialityLevel.PUBLIC)

    found = index.search_by_keyword(
        RetrievalQuery("pump leak"), scope=scope, filters=MetadataFilter(), limit=5
    )

    assert [found_chunk.chunk_id for found_chunk in found] == ["c2"]


def _chunk(chunk_id: str, version: str) -> ChunkToIndex:
    return ChunkToIndex(
        chunk_id=chunk_id,
        knowledge_item_id="item",
        version_tag=version,
        order=0,
        text="pump seal leak",
        token_count=3,
        owner_node_id=NodeIdentifier("a"),
        confidentiality=ConfidentialityLevel.PUBLIC,
    )


def test_the_index_total_counts_only_active_versions_when_an_old_version_is_stored() -> None:
    chunks = [_chunk("c1", "v1"), _chunk("c2", "v2"), _chunk("c3", "v2")]
    index = InMemoryVectorIndex(active_versions={"item": "v2"})
    index.upsert(chunks, FakeEmbedder().embed_documents(chunks))

    assert index.indexed_chunk_total() == 2
    assert index.indexed_chunk_count("item", "v1") == 1


def test_the_duplicate_reporter_fake_remembers_each_version_when_asked_to_report() -> None:
    reporter = FakeDuplicateReporter()

    reporter.report("item", "v2")

    assert reporter.reported == [("item", "v2")]
