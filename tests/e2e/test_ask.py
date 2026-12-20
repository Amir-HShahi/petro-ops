"""Ask a Node a question over the API and get a cited answer from the live index.

The fixtures must be ingested and indexed first (`docs/running-ingestion.md`). It skips
when Postgres, Ollama or the index is not there.
"""

import urllib.request
from collections.abc import Iterator

import psycopg
import pytest
from fastapi.testclient import TestClient

from offline_rag.bootstrap import build_knowledge, build_rag, build_rag_router
from offline_rag.knowledge.interface.api import create_app
from offline_rag.settings import Settings

pytestmark = [pytest.mark.e2e, pytest.mark.slow]


@pytest.fixture(scope="module")
def client() -> Iterator[TestClient]:
    settings = Settings()
    try:
        urllib.request.urlopen(settings.ollama_url + "/api/tags", timeout=2).close()
    except OSError as error:
        pytest.skip(f"Ollama at {settings.ollama_url} is not reachable: {error!r}")
    try:
        with psycopg.connect(settings.database_url, connect_timeout=3) as connection:
            row = connection.execute("SELECT count(*) FROM rag_chunk_index").fetchone()
    except psycopg.Error as error:
        pytest.skip(f"Postgres or the RAG index is not there: {error!r}")
    if row is None or row[0] == 0:
        pytest.skip("The RAG index is empty; ingest fixtures/docs and run `rag reindex`.")
    knowledge = build_knowledge(settings)
    rag = build_rag(settings, knowledge=knowledge, organization=knowledge.organization)
    app = create_app(
        submit_handler=knowledge.submit_handler,
        publish_version_handler=knowledge.publish_version_handler,
        reingest_handler=knowledge.reingest_handler,
        queries=knowledge.queries,
        max_file_mb=settings.max_file_mb,
        min_page_text_chars=settings.min_page_text_chars,
        extra_routers=[build_rag_router(rag)],
    )
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        rag.close()
        knowledge.close()


def test_index_status_counts_chunks_when_the_fixtures_are_indexed(client: TestClient) -> None:
    response = client.get("/rag/index-status")

    assert response.status_code == 200
    assert response.json()


def test_answer_cites_the_inspection_report_when_a_team_asks_about_its_riser(
    client: TestClient,
) -> None:
    response = client.post(
        "/rag/answers",
        json={
            "node_id": "sp12_inspection_team",
            "question": "What is the minimum allowable wall thickness of riser R-3?",
        },
    )

    body = response.json()
    assert response.status_code == 200, body
    assert body["is_knowledge_sufficient"] is True
    assert "17.5" in body["answer"]
    assert body["citations"]
    assert body["retrieved_chunk_count"] > 0


def test_answer_is_refused_with_problem_details_when_the_node_is_unknown(
    client: TestClient,
) -> None:
    response = client.post(
        "/rag/answers", json={"node_id": "no_such_node", "question": "Anything?"}
    )

    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/problem+json")
