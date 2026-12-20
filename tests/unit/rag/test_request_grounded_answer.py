import pytest
from structlog.testing import capture_logs
from tests.fakes.rag import (
    FakeAnswerGenerator,
    FakeEmbedder,
    FakeNodeHierarchy,
    FakeReranker,
    InMemoryVectorIndex,
)

from offline_rag.rag.application.commands import RequestGroundedAnswer
from offline_rag.rag.application.errors import NodeNotFoundError
from offline_rag.rag.application.request_grounded_answer import RequestGroundedAnswerHandler
from offline_rag.rag.domain.chunk_to_index import ChunkToIndex
from offline_rag.rag.domain.errors import QuestionEmptyError
from offline_rag.rag.domain.grounded_answer import (
    INSUFFICIENT_KNOWLEDGE_MESSAGE,
    Citation,
    GroundedAnswer,
)
from offline_rag.rag.infrastructure.errors import (
    AnswerMalformedError,
    EmbeddingUnavailableError,
    LlmUnavailableError,
    RerankerUnavailableError,
    VectorIndexUnavailableError,
)
from offline_rag.shared_kernel.confidentiality_level import ConfidentialityLevel
from offline_rag.shared_kernel.errors import InfrastructureError
from offline_rag.shared_kernel.node_identifier import NodeIdentifier

REGION = NodeIdentifier("region_south")
PLATFORM = NodeIdentifier("platform_sp12")
SIBLING = NodeIdentifier("platform_sp13")
UNIT = NodeIdentifier("unit_compressor")
QUESTION = "How is pump P-101 maintained?"


def chunk(
    chunk_id: str,
    owner: NodeIdentifier,
    *,
    text: str = "pump P-101 maintenance needs a seal check",
    confidentiality: ConfidentialityLevel = ConfidentialityLevel.INTERNAL,
) -> ChunkToIndex:
    return ChunkToIndex(
        chunk_id=chunk_id,
        knowledge_item_id=f"ki-{chunk_id}",
        version_tag="v1",
        order=0,
        text=f"{text} ({chunk_id})",
        token_count=10,
        page_or_section="p. 1",
        owner_node_id=owner,
        confidentiality=confidentiality,
    )


def cite(knowledge_item_id: str, quote: str = "seal check") -> Citation:
    return Citation(
        knowledge_item_id=knowledge_item_id, version="v1", page_or_section="p. 1", quote=quote
    )


def ask(question: str = QUESTION, node: NodeIdentifier = PLATFORM) -> RequestGroundedAnswer:
    return RequestGroundedAnswer(node_id=node, question=question)


@pytest.fixture
def hierarchy() -> FakeNodeHierarchy:
    return FakeNodeHierarchy(
        {
            REGION: ConfidentialityLevel.CONFIDENTIAL,
            PLATFORM: ConfidentialityLevel.INTERNAL,
            SIBLING: ConfidentialityLevel.INTERNAL,
            UNIT: ConfidentialityLevel.INTERNAL,
        },
        edges=[(REGION, PLATFORM), (REGION, SIBLING), (PLATFORM, UNIT)],
    )


@pytest.fixture
def index(embedder: FakeEmbedder) -> InMemoryVectorIndex:
    vector_index = InMemoryVectorIndex()
    chunks = [
        chunk("own", PLATFORM),
        chunk("child", UNIT),
        chunk("parent", REGION),
        chunk("sibling", SIBLING),
        chunk("secret", PLATFORM, confidentiality=ConfidentialityLevel.CONFIDENTIAL),
    ]
    vector_index.upsert(chunks, embedder.embed_documents(chunks))
    embedder.embedded_batches.clear()
    return vector_index


@pytest.fixture
def embedder() -> FakeEmbedder:
    return FakeEmbedder()


@pytest.fixture
def generator() -> FakeAnswerGenerator:
    return FakeAnswerGenerator(
        GroundedAnswer(
            answer="Check the seal.",
            is_knowledge_sufficient=True,
            missing_information="",
            citations=(cite("ki-own"),),
        )
    )


def build_handler(
    hierarchy: FakeNodeHierarchy,
    embedder: FakeEmbedder,
    index: InMemoryVectorIndex,
    generator: FakeAnswerGenerator,
    *,
    reranker: FakeReranker | None = None,
    top_k: int = 8,
    reranker_candidates: int = 20,
) -> RequestGroundedAnswerHandler:
    return RequestGroundedAnswerHandler(
        node_hierarchy=hierarchy,
        embedder=embedder,
        vector_index=index,
        answer_generator=generator,
        reranker=reranker,
        vector_candidates=30,
        keyword_candidates=30,
        rrf_k=60,
        top_k=top_k,
        reranker_candidates=reranker_candidates,
        context_max_tokens=4000,
    )


@pytest.fixture
def handler(
    hierarchy: FakeNodeHierarchy,
    embedder: FakeEmbedder,
    index: InMemoryVectorIndex,
    generator: FakeAnswerGenerator,
) -> RequestGroundedAnswerHandler:
    return build_handler(hierarchy, embedder, index, generator)


def context_chunk_ids(generator: FakeAnswerGenerator) -> set[str]:
    (_, _, context) = generator.calls[-1]
    return {passage.chunk.chunk_id for passage in context.passages}


def test_answer_returns_the_generated_answer_when_knowledge_is_found(
    handler: RequestGroundedAnswerHandler, generator: FakeAnswerGenerator
) -> None:
    answer = handler.answer(ask())

    assert answer.answer == "Check the seal."
    assert answer.is_knowledge_sufficient
    assert answer.citations == (cite("ki-own"),)
    assert answer.retrieved_chunk_count == 2
    assert len(generator.calls) == 1


def test_answer_passes_the_node_and_the_normalized_query_when_it_calls_the_generator(
    handler: RequestGroundedAnswerHandler, generator: FakeAnswerGenerator
) -> None:
    handler.answer(ask("  How is   pump P-101 maintained? "))

    node_id, query, _ = generator.calls[0]
    assert node_id == PLATFORM
    assert query.text == QUESTION


def test_answer_uses_own_and_lower_nodes_only_when_the_node_has_a_parent_and_siblings(
    handler: RequestGroundedAnswerHandler, generator: FakeAnswerGenerator
) -> None:
    handler.answer(ask())

    assert context_chunk_ids(generator) == {"own", "child"}


def test_answer_drops_a_sibling_citation_when_the_model_cites_out_of_scope_knowledge(
    handler: RequestGroundedAnswerHandler, generator: FakeAnswerGenerator
) -> None:
    generator.answer = GroundedAnswer(
        answer="Check the seal.",
        is_knowledge_sufficient=True,
        missing_information="",
        citations=(cite("ki-own"), cite("ki-sibling"), cite("ki-parent")),
    )

    answer = handler.answer(ask())

    assert answer.citations == (cite("ki-own"),)


def test_answer_leaves_out_items_above_the_node_limit_when_they_are_in_scope(
    handler: RequestGroundedAnswerHandler, generator: FakeAnswerGenerator
) -> None:
    handler.answer(ask())

    assert "secret" not in context_chunk_ids(generator)


def test_answer_logs_dropped_citations_by_id_when_they_are_outside_the_context(
    handler: RequestGroundedAnswerHandler, generator: FakeAnswerGenerator
) -> None:
    generator.answer = GroundedAnswer(
        answer="Check the seal.",
        is_knowledge_sufficient=True,
        missing_information="",
        citations=(cite("ki-own"), cite("ki-invented", quote="made up quote")),
    )

    with capture_logs() as logs:
        answer = handler.answer(ask())

    dropped = [entry for entry in logs if entry["event"] == "rag_citation_dropped"]
    assert answer.citations == (cite("ki-own"),)
    assert dropped == [
        {
            "event": "rag_citation_dropped",
            "log_level": "warning",
            "node_id": PLATFORM.value,
            "knowledge_item_id": "ki-invented",
            "version_tag": "v1",
        }
    ]
    assert all("made up quote" not in str(entry) for entry in logs)


def test_answer_is_insufficient_without_calling_the_generator_when_no_chunk_is_in_scope(
    hierarchy: FakeNodeHierarchy,
    embedder: FakeEmbedder,
    generator: FakeAnswerGenerator,
) -> None:
    index = InMemoryVectorIndex()
    chunks = [chunk("parent", REGION), chunk("sibling", SIBLING)]
    index.upsert(chunks, embedder.embed_documents(chunks))
    handler = build_handler(hierarchy, embedder, index, generator)

    answer = handler.answer(ask(node=UNIT))

    assert answer == GroundedAnswer.insufficient()
    assert answer.missing_information == INSUFFICIENT_KNOWLEDGE_MESSAGE
    assert answer.retrieved_chunk_count == 0
    assert generator.calls == []


def test_answer_raises_node_not_found_when_the_node_is_unknown(
    handler: RequestGroundedAnswerHandler, generator: FakeAnswerGenerator
) -> None:
    with pytest.raises(NodeNotFoundError) as error:
        handler.answer(ask(node=NodeIdentifier("platform_unknown")))

    assert error.value.code == "RAG_NODE_NOT_FOUND"
    assert generator.calls == []


def test_answer_raises_question_empty_when_the_question_is_blank(
    handler: RequestGroundedAnswerHandler, embedder: FakeEmbedder
) -> None:
    with pytest.raises(QuestionEmptyError):
        handler.answer(ask("   "))

    assert embedder.embedded_queries == []


def test_answer_raises_answer_malformed_when_the_generator_gives_up_after_its_attempts(
    handler: RequestGroundedAnswerHandler, generator: FakeAnswerGenerator
) -> None:
    generator.fail_with(AnswerMalformedError(attempt_count=2))

    with pytest.raises(AnswerMalformedError) as error:
        handler.answer(ask())

    assert error.value.code == "RAG_ANSWER_MALFORMED"
    assert error.value.details == {"attempt_count": 2}


@pytest.mark.parametrize(
    ("port", "error"),
    [
        ("embedder", EmbeddingUnavailableError("embeddinggemma:300m")),
        ("index", VectorIndexUnavailableError("search")),
        ("hierarchy", VectorIndexUnavailableError("read_nodes")),
        ("generator", LlmUnavailableError("gemma4:12b-it-qat")),
    ],
)
def test_answer_raises_the_port_error_when_a_port_is_down(
    hierarchy: FakeNodeHierarchy,
    embedder: FakeEmbedder,
    index: InMemoryVectorIndex,
    generator: FakeAnswerGenerator,
    port: str,
    error: InfrastructureError,
) -> None:
    ports = {"embedder": embedder, "index": index, "hierarchy": hierarchy, "generator": generator}
    ports[port].fail_with(error)
    handler = build_handler(hierarchy, embedder, index, generator)

    with pytest.raises(type(error)) as raised:
        handler.answer(ask())

    assert raised.value is error


def test_answer_raises_reranker_unavailable_when_the_reranker_is_down(
    hierarchy: FakeNodeHierarchy,
    embedder: FakeEmbedder,
    index: InMemoryVectorIndex,
    generator: FakeAnswerGenerator,
) -> None:
    reranker = FakeReranker()
    reranker.fail_with(RerankerUnavailableError("bge-reranker-v2-m3"))
    handler = build_handler(hierarchy, embedder, index, generator, reranker=reranker)

    with pytest.raises(RerankerUnavailableError):
        handler.answer(ask())

    assert generator.calls == []


def test_answer_keeps_the_best_fused_chunks_when_no_reranker_is_injected(
    hierarchy: FakeNodeHierarchy,
    embedder: FakeEmbedder,
    generator: FakeAnswerGenerator,
) -> None:
    index = InMemoryVectorIndex()
    chunks = [
        chunk("own", PLATFORM, text="pump P-101 maintenance needs a seal check"),
        chunk("child", UNIT, text="compressor log"),
    ]
    index.upsert(chunks, embedder.embed_documents(chunks))
    handler = build_handler(hierarchy, embedder, index, generator, top_k=1)

    answer = handler.answer(ask())

    assert context_chunk_ids(generator) == {"own"}
    assert answer.retrieved_chunk_count == 1


def test_answer_keeps_the_reranked_best_chunks_when_a_reranker_is_injected(
    hierarchy: FakeNodeHierarchy,
    embedder: FakeEmbedder,
    generator: FakeAnswerGenerator,
) -> None:
    index = InMemoryVectorIndex()
    chunks = [
        chunk("own", PLATFORM, text="pump P-101 maintenance needs a seal check"),
        chunk("child", UNIT, text="compressor log"),
    ]
    index.upsert(chunks, embedder.embed_documents(chunks))
    reranker = FakeReranker({"child": 0.9, "own": 0.1})
    handler = build_handler(hierarchy, embedder, index, generator, reranker=reranker, top_k=1)

    handler.answer(ask())

    assert context_chunk_ids(generator) == {"child"}


def test_answer_sends_only_the_candidate_count_to_the_reranker_when_more_chunks_are_fused(
    hierarchy: FakeNodeHierarchy,
    embedder: FakeEmbedder,
    index: InMemoryVectorIndex,
    generator: FakeAnswerGenerator,
) -> None:
    reranker = FakeReranker()
    handler = build_handler(
        hierarchy, embedder, index, generator, reranker=reranker, top_k=1, reranker_candidates=1
    )

    handler.answer(ask())

    (_, candidates) = reranker.calls[0]
    assert len(candidates) == 1


def test_answer_skips_the_reranker_when_no_chunk_is_found(
    hierarchy: FakeNodeHierarchy,
    embedder: FakeEmbedder,
    generator: FakeAnswerGenerator,
) -> None:
    reranker = FakeReranker()
    handler = build_handler(
        hierarchy, embedder, InMemoryVectorIndex(), generator, reranker=reranker
    )

    answer = handler.answer(ask())

    assert answer == GroundedAnswer.insufficient()
    assert reranker.calls == []
