from pathlib import Path
from typing import Any

import pytest

from offline_rag.rag.domain.chunk_to_index import ChunkToIndex
from offline_rag.rag.domain.retrieval_query import RetrievalQuery
from offline_rag.rag.infrastructure.errors import (
    EmbeddingUnavailableError,
    ModelRegistryUnavailableError,
    ModelUrlNotLocalError,
)
from offline_rag.rag.infrastructure.ollama_client import OllamaClient
from offline_rag.rag.infrastructure.ollama_embedder import OllamaEmbedder
from offline_rag.shared_kernel.confidentiality_level import ConfidentialityLevel
from offline_rag.shared_kernel.node_identifier import NodeIdentifier

MANIFEST = Path(__file__).parents[3] / "models" / "manifest.yaml"


def make_chunk(text: str, heading_path: tuple[str, ...] = ()) -> ChunkToIndex:
    return ChunkToIndex(
        chunk_id="c1",
        knowledge_item_id="k1",
        version_tag="v1",
        order=0,
        text=text,
        token_count=3,
        heading_path=heading_path,
        owner_node_id=NodeIdentifier("n1"),
        confidentiality=ConfidentialityLevel.PUBLIC,
    )


class Recorder:
    def __init__(self, reply: dict[str, Any] | Exception) -> None:
        self.reply = reply
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((path, body))
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


def build(
    monkeypatch: pytest.MonkeyPatch, reply: dict[str, Any] | Exception
) -> tuple[OllamaEmbedder, Recorder]:
    recorder = Recorder(reply)
    monkeypatch.setattr(OllamaClient, "post", lambda _c, path, body: recorder.post(path, body))
    embedder = OllamaEmbedder(
        base_url="http://127.0.0.1:11434", timeout_s=5, model_manifest_path=MANIFEST
    )
    return embedder, recorder


def test_embed_documents_writes_heading_path_and_text_when_chunk_has_headings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    embedder, recorder = build(monkeypatch, {"embeddings": [[0.5, 1.0]]})

    result = embedder.embed_documents([make_chunk("Seal text", ("Pumps", "Seals"))])

    path, body = recorder.calls[0]
    assert path == "/api/embed"
    assert body["input"] == ["title: Pumps > Seals | text: Seal text"]
    assert body["truncate"] is False
    assert body["model"] == "embeddinggemma:300m"
    assert result == [(0.5, 1.0)]


def test_embed_documents_writes_none_when_chunk_has_no_headings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    embedder, recorder = build(monkeypatch, {"embeddings": [[1.0]]})

    embedder.embed_documents([make_chunk("Plain")])

    assert recorder.calls[0][1]["input"] == ["title: none | text: Plain"]


def test_embed_documents_makes_no_call_when_there_are_no_chunks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    embedder, recorder = build(monkeypatch, {"embeddings": []})

    assert embedder.embed_documents([]) == []
    assert recorder.calls == []


def test_embed_query_uses_the_search_result_format_when_given_a_question(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    embedder, recorder = build(monkeypatch, {"embeddings": [[0.1, 0.2]]})

    result = embedder.embed_query(RetrievalQuery("  what is   P-101? "))

    assert recorder.calls[0][1]["input"] == ["task: search result | query: what is P-101?"]
    assert result == (0.1, 0.2)


@pytest.mark.parametrize(
    "reply",
    [OSError("down"), {"unexpected": 1}, {"embeddings": []}, {"embeddings": [["x"]]}],
)
def test_embed_query_raises_unavailable_when_ollama_fails_or_replies_badly(
    monkeypatch: pytest.MonkeyPatch, reply: dict[str, Any] | Exception
) -> None:
    embedder, _ = build(monkeypatch, reply)

    with pytest.raises(EmbeddingUnavailableError):
        embedder.embed_query(RetrievalQuery("q"))


def test_embedder_rejects_a_remote_url_when_created() -> None:
    with pytest.raises(ModelUrlNotLocalError):
        OllamaEmbedder(
            base_url="http://example.com:11434", timeout_s=5, model_manifest_path=MANIFEST
        )


def test_embedder_raises_registry_unavailable_when_the_manifest_is_missing(tmp_path: Path) -> None:
    with pytest.raises(ModelRegistryUnavailableError) as raised:
        OllamaEmbedder(
            base_url="http://127.0.0.1:1",
            timeout_s=5,
            model_manifest_path=tmp_path / "missing.yaml",
        )

    assert raised.value.code == "RAG_MODEL_REGISTRY_UNAVAILABLE"
