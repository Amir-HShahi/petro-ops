import urllib.request
from pathlib import Path

import pytest

from offline_rag.rag.domain.context_assembly import AssembledContext, ContextPassage
from offline_rag.rag.domain.retrieval_query import RetrievalQuery
from offline_rag.rag.domain.retrieved_chunk import RetrievedChunk, SimilarityScore
from offline_rag.rag.infrastructure.ollama_answer_generator import OllamaAnswerGenerator
from offline_rag.shared_kernel.node_identifier import NodeIdentifier

OLLAMA_URL = "http://127.0.0.1:11434"
ROOT = Path(__file__).parents[3]

pytestmark = [pytest.mark.integration, pytest.mark.slow]


@pytest.fixture(scope="module")
def generator() -> OllamaAnswerGenerator:
    try:
        urllib.request.urlopen(OLLAMA_URL + "/api/tags", timeout=2).close()
    except OSError as error:
        pytest.skip(f"Ollama at {OLLAMA_URL} is not reachable: {error!r}")
    return OllamaAnswerGenerator(
        base_url=OLLAMA_URL,
        timeout_s=600,
        prompts_dir=ROOT / "prompts",
        model_manifest_path=ROOT / "models" / "manifest.yaml",
        max_attempts=2,
    )


def test_generate_answers_from_the_context_and_cites_its_source(
    generator: OllamaAnswerGenerator,
) -> None:
    chunk = RetrievedChunk(
        chunk_id="c1",
        knowledge_item_id="item-7",
        version_tag="v2",
        order=0,
        page_or_section="p. 4",
        text="The mechanical seal of pump P-101 must be replaced every 12 months.",
        token_count=16,
        score=SimilarityScore(1.0),
    )

    answer = generator.generate(
        node_id=NodeIdentifier("platform_sp12"),
        query=RetrievalQuery("How often must the seal of pump P-101 be replaced?"),
        context=AssembledContext(passages=(ContextPassage(number=1, chunk=chunk),)),
    )

    assert answer.is_knowledge_sufficient is True
    assert "12" in answer.answer
    assert any(
        citation.knowledge_item_id == "item-7" and citation.version == "v2"
        for citation in answer.citations
    )
