"""Reorders retrieved chunks with the BAAI/bge-reranker-v2-m3 cross-encoder (ADR 0017)."""

from collections.abc import Callable, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

import structlog

from offline_rag.rag.domain.retrieval_query import RetrievalQuery
from offline_rag.rag.domain.retrieved_chunk import RetrievedChunk, SimilarityScore
from offline_rag.rag.infrastructure.errors import RerankerUnavailableError

log = structlog.get_logger()

MODEL_NAME = "BAAI/bge-reranker-v2-m3"
_MAX_PAIR_TOKENS = 1024

PairScorer = Callable[[list[tuple[str, str]]], list[float]]
ScorerLoader = Callable[[Path], PairScorer]


class CrossEncoderReranker:
    """The `Reranker` port. The model loads on the first call and stays loaded."""

    def __init__(
        self, *, model_dir: Path, batch_size: int = 8, scorer_loader: ScorerLoader | None = None
    ) -> None:
        """Create the reranker without loading the model.

        Args:
            model_dir: The folder with the downloaded weights.
            batch_size: How many (question, chunk) pairs go through the model at once.
            scorer_loader: Builds the scoring function from `model_dir`. Tests pass a
                fake, so no weights are needed.
        """
        self._model_dir = model_dir
        self._scorer_loader = scorer_loader or _transformers_loader(batch_size)
        self._scorer: PairScorer | None = None

    def rerank(
        self, query: RetrievalQuery, chunks: Sequence[RetrievedChunk]
    ) -> list[RetrievedChunk]:
        """Return the same chunks, best first, each carrying its reranker score.

        Raises:
            RerankerUnavailableError: The model could not be loaded or run.
        """
        if not chunks:
            return []
        try:
            if self._scorer is None:
                self._scorer = self._scorer_loader(self._model_dir)
                log.info("reranker_loaded", model=MODEL_NAME)
            scores = self._scorer([(query.text, chunk.text) for chunk in chunks])
            rescored = [
                replace(chunk, score=SimilarityScore(score))
                for chunk, score in zip(chunks, scores, strict=True)
            ]
        except Exception as error:
            log.warning("reranker_failed", model=MODEL_NAME, error=type(error).__name__)
            raise RerankerUnavailableError(MODEL_NAME) from error
        # sorted() is stable, so equal scores keep the fused order.
        return sorted(rescored, key=lambda chunk: chunk.score.value, reverse=True)


def _transformers_loader(batch_size: int) -> ScorerLoader:
    def load(model_dir: Path) -> PairScorer:
        # Imported here so the app starts, and the unit tests run, without loading torch.
        import torch
        from transformers import (
            AutoModelForSequenceClassification,
            AutoTokenizer,
        )

        # local_files_only blocks any hub download, which keeps the run offline.
        tokenizer: Any = AutoTokenizer.from_pretrained(model_dir, local_files_only=True)
        model: Any = AutoModelForSequenceClassification.from_pretrained(
            model_dir, local_files_only=True
        )
        if torch.cuda.is_available():
            device = "cuda"
        elif torch.backends.mps.is_available():
            device = "mps"
        else:
            device = "cpu"
        model.to(device).eval()

        def score(pairs: list[tuple[str, str]]) -> list[float]:
            scores: list[float] = []
            with torch.no_grad():
                for start in range(0, len(pairs), batch_size):
                    batch = pairs[start : start + batch_size]
                    inputs = tokenizer(
                        [question for question, _ in batch],
                        [text for _, text in batch],
                        padding=True,
                        truncation=True,
                        max_length=_MAX_PAIR_TOKENS,
                        return_tensors="pt",
                    ).to(device)
                    logits = model(**inputs).logits.view(-1).float()
                    scores.extend(float(value) for value in logits.cpu())
            return scores

        return score

    return load
