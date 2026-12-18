from pathlib import Path

import pytest

from offline_rag.rag.domain.retrieval_query import RetrievalQuery
from offline_rag.rag.domain.retrieved_chunk import RetrievedChunk, SimilarityScore
from offline_rag.rag.infrastructure.cross_encoder_reranker import CrossEncoderReranker

MODEL_DIR = Path(__file__).parents[3] / "models" / "bge-reranker-v2-m3"

pytestmark = [
    pytest.mark.integration,
    pytest.mark.slow,
    pytest.mark.skipif(
        not (MODEL_DIR / "config.json").exists(),
        reason=f"Reranker weights are not downloaded in {MODEL_DIR.name}.",
    ),
]


def chunk(chunk_id: str, text: str) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=chunk_id,
        knowledge_item_id="k1",
        version_tag="v1",
        order=0,
        page_or_section="",
        text=text,
        token_count=10,
        score=SimilarityScore(0.0),
    )


def test_rerank_puts_the_chunk_that_answers_the_question_first() -> None:
    reranker = CrossEncoderReranker(model_dir=MODEL_DIR)

    result = reranker.rerank(
        RetrievalQuery("How often are pump seals replaced?"),
        [
            chunk("off", "The cafeteria opens at noon."),
            chunk("on", "Pump seals are replaced yearly."),
        ],
    )

    assert result[0].chunk_id == "on"
