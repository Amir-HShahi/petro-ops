import pytest
from fastapi.testclient import TestClient
from tests.fakes.knowledge import (
    FakeIngestionQueueMonitor,
    InMemoryExtractedContentRepository,
    InMemoryKnowledgeChunkRepository,
    InMemoryKnowledgeIngestionRepository,
    InMemoryKnowledgeItemRepository,
)
from tests.fakes.knowledge_api import build_api_client
from tests.fakes.rag import (
    FakeAnswerGenerator,
    FakeEmbedder,
    FakeNodeHierarchy,
    FakeReranker,
    InMemoryVectorIndex,
)

from offline_rag.rag.application.request_grounded_answer import RequestGroundedAnswerHandler
from offline_rag.rag.domain.chunk_to_index import ChunkToIndex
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
from offline_rag.rag.interface.api import RagRouteHandlers, create_rag_router
from offline_rag.shared_kernel.confidentiality_level import ConfidentialityLevel
from offline_rag.shared_kernel.errors import InfrastructureError
from offline_rag.shared_kernel.node_identifier import NodeIdentifier

PLATFORM = NodeIdentifier("platform_sp12")
QUESTION = "How is pump P-101 maintained?"
BODY = {"node_id": "platform_sp12", "question": QUESTION}


class StubIndexStatus:
    def indexed_chunk_total(self) -> int:
        return 7


class Parts:
    def __init__(self) -> None:
        self.embedder = FakeEmbedder()
        self.index = InMemoryVectorIndex()
        self.reranker = FakeReranker()
        self.generator = FakeAnswerGenerator(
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
                    Citation(
                        knowledge_item_id="ki-elsewhere",
                        version="v1",
                        page_or_section="p. 9",
                        quote="invented",
                    ),
                ),
            )
        )
        chunk = ChunkToIndex(
            chunk_id="c1",
            knowledge_item_id="ki-1",
            version_tag="v1",
            order=0,
            text="pump P-101 maintenance needs a seal check",
            token_count=10,
            page_or_section="p. 1",
            owner_node_id=PLATFORM,
            confidentiality=ConfidentialityLevel.INTERNAL,
        )
        self.index.upsert([chunk], self.embedder.embed_documents([chunk]))


@pytest.fixture
def parts() -> Parts:
    return Parts()


@pytest.fixture
def client(parts: Parts) -> TestClient:
    handler = RequestGroundedAnswerHandler(
        node_hierarchy=FakeNodeHierarchy({PLATFORM: ConfidentialityLevel.INTERNAL}),
        embedder=parts.embedder,
        vector_index=parts.index,
        answer_generator=parts.generator,
        reranker=parts.reranker,
        vector_candidates=10,
        keyword_candidates=10,
        rrf_k=60,
        top_k=8,
        reranker_candidates=20,
        context_max_tokens=1000,
    )
    router = create_rag_router(
        RagRouteHandlers(request_answer=handler, index_status=StubIndexStatus())
    )
    ingestions = InMemoryKnowledgeIngestionRepository(InMemoryKnowledgeItemRepository())
    return build_api_client(
        ingestions=ingestions,
        contents=InMemoryExtractedContentRepository(),
        chunks=InMemoryKnowledgeChunkRepository(ingestions.item_repository),
        queue_monitor=FakeIngestionQueueMonitor([]),
        extra_routers=[router],
    )


def test_answer_has_the_contract_shape_and_drops_citations_outside_the_context(
    client: TestClient,
):
    response = client.post("/rag/answers", json=BODY)

    assert response.status_code == 200
    assert response.json() == {
        "answer": "Check the seal.",
        "is_knowledge_sufficient": True,
        "missing_information": "",
        "citations": [
            {
                "knowledge_item_id": "ki-1",
                "version": "v1",
                "page_or_section": "p. 1",
                "quote": "seal check",
            }
        ],
        "retrieved_chunk_count": 1,
    }


def test_filters_that_match_nothing_return_the_insufficient_answer_without_the_llm(
    client: TestClient, parts: Parts
):
    body = {**BODY, "filters": {"metadata": {"equipment": "P-999"}, "document_type": "PDF"}}

    response = client.post("/rag/answers", json=body)

    assert response.status_code == 200
    assert response.json()["is_knowledge_sufficient"] is False
    assert response.json()["missing_information"] == INSUFFICIENT_KNOWLEDGE_MESSAGE
    assert response.json()["retrieved_chunk_count"] == 0
    assert parts.generator.calls == []


@pytest.mark.parametrize(
    ("body", "code", "field"),
    [
        ({**BODY, "question": "   "}, "RAG_QUESTION_EMPTY", None),
        ({**BODY, "filters": {"from_date": "last week"}}, "RAG_FILTER_INVALID", "from_date"),
        (
            {**BODY, "filters": {"from_date": "2026-02-01", "to_date": "2026-01-01"}},
            "RAG_FILTER_INVALID",
            "from_date",
        ),
    ],
)
def test_broken_questions_and_filters_are_422_problems(
    client: TestClient,
    body: dict,
    code: str,
    field: str | None,  # type: ignore[type-arg]
):
    response = client.post("/rag/answers", json=body)

    problem = response.json()
    assert response.status_code == 422
    assert response.headers["content-type"].startswith("application/problem+json")
    assert problem["type"] == code
    assert problem["request_id"]
    assert problem["details"].get("field") == field


def test_unknown_node_is_a_404_problem(client: TestClient):
    response = client.post("/rag/answers", json={**BODY, "node_id": "nowhere"})

    assert response.status_code == 404
    assert response.json()["type"] == "RAG_NODE_NOT_FOUND"
    assert response.json()["details"] == {"node_id": "nowhere"}


def test_missing_field_is_a_request_problem(client: TestClient):
    response = client.post("/rag/answers", json={"question": QUESTION})

    assert response.status_code == 422
    assert response.json()["type"] == "KNOWLEDGE_REQUEST_INVALID"


@pytest.mark.parametrize(
    ("part", "error"),
    [
        ("embedder", EmbeddingUnavailableError("embeddinggemma")),
        ("index", VectorIndexUnavailableError("search")),
        ("generator", LlmUnavailableError("gemma")),
        ("generator", AnswerMalformedError(attempt_count=2)),
        ("reranker", RerankerUnavailableError("bge-reranker")),
    ],
)
def test_every_infrastructure_code_is_a_503_problem(
    client: TestClient, parts: Parts, part: str, error: InfrastructureError
):
    getattr(parts, part).fail_with(error)

    response = client.post("/rag/answers", json=BODY)

    assert response.status_code == 503
    assert response.json()["type"] == error.code
    assert response.json()["title"] == "Service unavailable"


def test_index_status_reports_the_indexed_chunk_count(client: TestClient):
    response = client.get("/rag/index-status")

    assert response.status_code == 200
    assert response.json() == {"indexed_chunk_count": 7}
