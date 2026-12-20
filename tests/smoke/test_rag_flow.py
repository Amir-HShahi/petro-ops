from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from tests.fakes.rag import FakeAnswerGenerator, FakeEmbedder
from tests.integration.rag.pgvector_schema import pgvector_url  # noqa: F401

from offline_rag.bootstrap import (
    KnowledgeWiring,
    build_indexing_step,
    build_knowledge,
    build_organization,
    build_rag,
    build_rag_router,
)
from offline_rag.knowledge.application.commands import RunIngestionStep, SubmitKnowledgeItem
from offline_rag.knowledge.application.ports import IngestionLane
from offline_rag.knowledge.application.run_ingestion_step import IngestionStepOutcome
from offline_rag.knowledge.domain.knowledge_scope import ConfidentialityLevel, KnowledgeScope
from offline_rag.organization.interface.node_registry_file import read_node_registry
from offline_rag.rag.domain.grounded_answer import GroundedAnswer
from offline_rag.settings import Settings
from offline_rag.shared_kernel.metadata_record import MetadataRecord
from offline_rag.shared_kernel.node_identifier import NodeIdentifier

pytestmark = pytest.mark.smoke

ROOT = Path(__file__).parents[2]
INSPECTION = ROOT / "fixtures" / "docs" / "cases" / "inspection_sp12_riser_r3_2026_v2.docx"
TEAM = NodeIdentifier("sp12_inspection_team")


class WideFakeEmbedder(FakeEmbedder):
    """The fake embedder at the width of the `rag_chunk_index.embedding` column."""

    dimension = 768


@pytest.fixture
def settings(tmp_path: Path, pgvector_url: str) -> Settings:  # noqa: F811
    registered = Settings(
        data_dir=tmp_path / "data",
        database_url=pgvector_url,
        node_registry_path=ROOT / "fixtures" / "registry" / "nodes.csv",
        prompts_dir=ROOT / "prompts",
        model_manifest_path=ROOT / "models" / "manifest.yaml",
        # Nothing listens here: a call that reached Ollama would fail the test.
        ollama_url="http://127.0.0.1:9",
        reranker_is_enabled=False,
        log_level="error",
    )
    organization = build_organization(registered)
    try:
        for command in read_node_registry(registered.node_registry_path):
            organization.register_node_handler.register(command)
    finally:
        organization.close()
    return registered


@pytest.fixture
def knowledge(settings: Settings) -> Iterator[KnowledgeWiring]:
    wiring = build_knowledge(settings)
    yield wiring
    wiring.close()


def test_fixture_is_ingested_indexed_and_answered_through_the_wired_handlers(
    settings: Settings, knowledge: KnowledgeWiring
):
    receipt = knowledge.submit_handler.submit(
        SubmitKnowledgeItem(
            owner_node_id=TEAM,
            source_file_name=INSPECTION.name,
            content=INSPECTION.read_bytes(),
            scope=KnowledgeScope(confidentiality=ConfidentialityLevel.INTERNAL),
            metadata=MetadataRecord(project="SP-12"),
        )
    )
    for lane in (IngestionLane.TEXT, IngestionLane.CHUNKING):
        knowledge.run_step_handler.run(
            RunIngestionStep(ingestion_id=receipt.ingestion_id, lane=lane)
        )

    generator = FakeAnswerGenerator(
        GroundedAnswer(
            answer="Riser R-3 shows wall loss.",
            is_knowledge_sufficient=True,
            missing_information="",
        )
    )
    rag = build_rag(
        settings,
        knowledge=knowledge,
        organization=knowledge.organization,
        embedder=WideFakeEmbedder(),
        answer_generator=generator,
    )
    try:
        outcome = build_indexing_step(settings, knowledge=knowledge, rag=rag).run(
            RunIngestionStep(ingestion_id=receipt.ingestion_id, lane=IngestionLane.INDEXING)
        )
        indexed = rag.vector_index.indexed_chunk_count(receipt.item_id, "v1")

        app = FastAPI()
        app.include_router(build_rag_router(rag))
        client = TestClient(app)
        status = client.get("/rag/index-status")
        answer = client.post(
            "/rag/answers",
            json={"node_id": TEAM.value, "question": "What wall loss was found on riser R-3?"},
        )
    finally:
        rag.close()

    assert outcome is IngestionStepOutcome.DONE
    assert indexed > 0
    assert status.status_code == 200
    assert answer.status_code == 200
    body = answer.json()
    assert body["answer"] == "Riser R-3 shows wall loss."
    assert body["retrieved_chunk_count"] > 0
    [(node_id, _, context)] = generator.calls
    assert node_id == TEAM
    assert {passage.chunk.knowledge_item_id for passage in context.passages} == {receipt.item_id}
