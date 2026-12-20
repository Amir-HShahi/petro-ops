"""Embeds chunks and questions with embeddinggemma on the local Ollama server."""

import time
from collections.abc import Sequence
from pathlib import Path

import structlog

from offline_rag.rag.domain.chunk_to_index import ChunkToIndex, Embedding
from offline_rag.rag.domain.retrieval_query import RetrievalQuery
from offline_rag.rag.infrastructure.errors import EmbeddingUnavailableError
from offline_rag.rag.infrastructure.model_registry import load_model
from offline_rag.rag.infrastructure.ollama_client import OllamaClient

log = structlog.get_logger()


class OllamaEmbedder:
    """The `Embedder` port on Ollama's `/api/embed`."""

    def __init__(self, *, base_url: str, timeout_s: int, model_manifest_path: Path) -> None:
        """Create the embedder.

        Args:
            base_url: The Ollama server. Only loopback addresses are accepted.
            timeout_s: How long one request may take.
            model_manifest_path: The `models/manifest.yaml` file, for the `embedding` role.

        Raises:
            ModelUrlNotLocalError: `base_url` is not loopback.
            ModelRegistryUnavailableError: The manifest has no embedding model.
        """
        self._client = OllamaClient(base_url=base_url, timeout_s=timeout_s)
        self._model = load_model(role="embedding", model_manifest_path=model_manifest_path)

    def embed_documents(self, chunks: Sequence[ChunkToIndex]) -> list[Embedding]:
        """Return one embedding per chunk, in the same order.

        Raises:
            EmbeddingUnavailableError: The model did not answer.
        """
        if not chunks:
            return []
        return self._embed([_document_text(chunk) for chunk in chunks])

    def embed_query(self, query: RetrievalQuery) -> Embedding:
        """Return the embedding of a question.

        Raises:
            EmbeddingUnavailableError: The model did not answer.
        """
        return self._embed([f"task: search result | query: {query.text}"])[0]

    def _embed(self, texts: list[str]) -> list[Embedding]:
        started = time.monotonic()
        try:
            reply = self._client.post(
                "/api/embed",
                # An over-long text must fail, not be cut silently and index a partial chunk.
                {"model": self._model.name, "input": texts, "truncate": False},
            )
            embeddings = tuple(tuple(float(value) for value in row) for row in reply["embeddings"])
        except (OSError, KeyError, TypeError, ValueError) as error:
            log.warning("embedding_failed", model=self._model.name, error=type(error).__name__)
            raise EmbeddingUnavailableError(self._model.name) from error
        if len(embeddings) != len(texts):
            log.warning("embedding_count_mismatch", model=self._model.name)
            raise EmbeddingUnavailableError(self._model.name)
        log.info(
            "embedding_called",
            model=self._model.name,
            model_digest=self._model.digest,
            text_count=len(texts),
            duration_s=round(time.monotonic() - started, 2),
        )
        return list(embeddings)


def _document_text(chunk: ChunkToIndex) -> str:
    heading = " > ".join(chunk.heading_path) or "none"
    return f"title: {heading} | text: {chunk.text}"
