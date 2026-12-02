from pathlib import Path

import pytest

from offline_rag.rag.domain.retrieval_query import RetrievalQuery
from offline_rag.rag.domain.retrieved_chunk import RetrievedChunk, SimilarityScore
from offline_rag.rag.infrastructure.cross_encoder_reranker import CrossEncoderReranker, PairScorer
from offline_rag.rag.infrastructure.errors import RerankerUnavailableError


def make_chunk(chunk_id: str, text: str, score: float = 0.0) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=chunk_id,
        knowledge_item_id="k1",
        version_tag="v1",
        order=0,
        page_or_section="",
        text=text,
        token_count=1,
        score=SimilarityScore(score),
    )


def length_scorer(pairs: list[tuple[str, str]]) -> list[float]:
    return [float(len(text)) for _, text in pairs]


def test_rerank_orders_chunks_best_first_and_sets_the_reranker_score() -> None:
    reranker = CrossEncoderReranker(model_dir=Path("x"), scorer_loader=lambda _: length_scorer)
    chunks = [make_chunk("a", "xx", 0.9), make_chunk("b", "xxxx", 0.1)]

    result = reranker.rerank(RetrievalQuery("q"), chunks)

    assert [chunk.chunk_id for chunk in result] == ["b", "a"]
    assert result[0].score == SimilarityScore(4.0)


def test_rerank_keeps_input_order_when_scores_tie() -> None:
    reranker = CrossEncoderReranker(model_dir=Path("x"), scorer_loader=lambda _: length_scorer)

    result = reranker.rerank(
        RetrievalQuery("q"), [make_chunk("a", "xx"), make_chunk("b", "yy"), make_chunk("c", "zz")]
    )

    assert [chunk.chunk_id for chunk in result] == ["a", "b", "c"]


def test_rerank_returns_empty_without_loading_when_there_are_no_chunks() -> None:
    def loader(_: Path) -> PairScorer:
        raise AssertionError

    assert (
        CrossEncoderReranker(model_dir=Path("x"), scorer_loader=loader).rerank(
            RetrievalQuery("q"), []
        )
        == []
    )


def test_rerank_loads_the_model_once_when_called_twice() -> None:
    loads: list[Path] = []

    def loader(model_dir: Path) -> PairScorer:
        loads.append(model_dir)
        return length_scorer

    reranker = CrossEncoderReranker(model_dir=Path("weights"), scorer_loader=loader)
    reranker.rerank(RetrievalQuery("q"), [make_chunk("a", "x")])
    reranker.rerank(RetrievalQuery("q"), [make_chunk("a", "x")])

    assert loads == [Path("weights")]


def test_rerank_passes_the_question_with_each_chunk_text() -> None:
    seen: list[tuple[str, str]] = []

    def scorer(pairs: list[tuple[str, str]]) -> list[float]:
        seen.extend(pairs)
        return [1.0] * len(pairs)

    CrossEncoderReranker(model_dir=Path("x"), scorer_loader=lambda _: scorer).rerank(
        RetrievalQuery("what"), [make_chunk("a", "text a")]
    )

    assert seen == [("what", "text a")]


def test_rerank_raises_unavailable_when_the_model_folder_is_missing(tmp_path: Path) -> None:
    reranker = CrossEncoderReranker(model_dir=tmp_path / "missing")

    with pytest.raises(RerankerUnavailableError):
        reranker.rerank(RetrievalQuery("q"), [make_chunk("a", "x")])


def test_rerank_raises_unavailable_when_the_scorer_fails() -> None:
    def scorer(_: list[tuple[str, str]]) -> list[float]:
        raise RuntimeError

    reranker = CrossEncoderReranker(model_dir=Path("x"), scorer_loader=lambda _: scorer)

    with pytest.raises(RerankerUnavailableError):
        reranker.rerank(RetrievalQuery("q"), [make_chunk("a", "x")])
