import math
import urllib.request
from pathlib import Path

import pytest

from offline_rag.rag.domain.chunk_to_index import ChunkToIndex, Embedding
from offline_rag.rag.domain.retrieval_query import RetrievalQuery
from offline_rag.rag.infrastructure.ollama_embedder import OllamaEmbedder
from offline_rag.shared_kernel.confidentiality_level import ConfidentialityLevel
from offline_rag.shared_kernel.node_identifier import NodeIdentifier

OLLAMA_URL = "http://127.0.0.1:11434"
MANIFEST = Path(__file__).parents[3] / "models" / "manifest.yaml"

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def embedder() -> OllamaEmbedder:
    try:
        urllib.request.urlopen(OLLAMA_URL + "/api/tags", timeout=2).close()
    except OSError as error:
        pytest.skip(f"Ollama at {OLLAMA_URL} is not reachable: {error!r}")
    return OllamaEmbedder(base_url=OLLAMA_URL, timeout_s=120, model_manifest_path=MANIFEST)


def chunk(text: str) -> ChunkToIndex:
    return ChunkToIndex(
        chunk_id=text[:8],
        knowledge_item_id="k1",
        version_tag="v1",
        order=0,
        text=text,
        token_count=10,
        heading_path=("Pumps",),
        owner_node_id=NodeIdentifier("n1"),
        confidentiality=ConfidentialityLevel.PUBLIC,
    )


def cosine(a: Embedding, b: Embedding) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    return dot / (math.hypot(*a) * math.hypot(*b))


def test_embed_documents_returns_768_dimensions_in_input_order(embedder: OllamaEmbedder) -> None:
    result = embedder.embed_documents([chunk("Pump seals are replaced every year."), chunk("Cats")])

    assert [len(vector) for vector in result] == [768, 768]


def test_embed_query_is_closer_to_the_relevant_chunk_than_to_an_unrelated_one(
    embedder: OllamaEmbedder,
) -> None:
    relevant, unrelated = embedder.embed_documents(
        [chunk("Pump seals are replaced every year."), chunk("The cafeteria opens at noon.")]
    )

    query = embedder.embed_query(RetrievalQuery("How often are pump seals replaced?"))

    assert len(query) == 768
    assert cosine(query, relevant) > cosine(query, unrelated)
