from pathlib import Path

import pytest
from tests.integration.rag.pgvector_schema import pgvector_url  # noqa: F401

from offline_rag.bootstrap import build_knowledge, build_organization
from offline_rag.knowledge.application.commands import RunIngestionStep, SubmitKnowledgeItem
from offline_rag.knowledge.application.ports import IngestionLane
from offline_rag.knowledge.domain.knowledge_scope import ConfidentialityLevel, KnowledgeScope
from offline_rag.organization.interface.node_registry_file import read_node_registry
from offline_rag.rag.infrastructure.knowledge_chunk_source import KnowledgeChunkSource
from offline_rag.rag.infrastructure.organization_node_hierarchy import OrganizationNodeHierarchy
from offline_rag.settings import Settings
from offline_rag.shared_kernel.metadata_record import MetadataRecord
from offline_rag.shared_kernel.node_identifier import NodeIdentifier

pytestmark = pytest.mark.integration

ROOT = Path(__file__).parents[3]
INSPECTION_V2 = ROOT / "fixtures" / "docs" / "cases" / "inspection_sp12_riser_r3_2026_v2.docx"
TEAM = NodeIdentifier("sp12_inspection_team")
PLATFORM = NodeIdentifier("platform_sp12")


@pytest.fixture
def settings(tmp_path: Path, pgvector_url: str) -> Settings:  # noqa: F811
    """Return settings for a pgvector schema whose Nodes are the case-study registry."""
    registered = Settings(
        data_dir=tmp_path / "data",
        database_url=pgvector_url,
        node_registry_path=ROOT / "fixtures" / "registry" / "nodes.csv",
        prompts_dir=ROOT / "prompts",
        model_manifest_path=ROOT / "models" / "manifest.yaml",
        ollama_url="http://127.0.0.1:9",
        log_level="error",
    )
    organization = build_organization(registered)
    try:
        for command in read_node_registry(registered.node_registry_path):
            organization.register_node_handler.register(command)
    finally:
        organization.close()
    return registered


def test_chunks_and_active_version_are_read_with_item_metadata_when_a_docx_is_chunked(
    settings: Settings,
):
    knowledge = build_knowledge(settings)
    try:
        receipt = knowledge.submit_handler.submit(
            SubmitKnowledgeItem(
                owner_node_id=TEAM,
                source_file_name=INSPECTION_V2.name,
                content=INSPECTION_V2.read_bytes(),
                scope=KnowledgeScope(confidentiality=ConfidentialityLevel.CONFIDENTIAL),
                metadata=MetadataRecord(project="SP-12"),
            )
        )
        for lane in (IngestionLane.TEXT, IngestionLane.CHUNKING):
            knowledge.run_step_handler.run(
                RunIngestionStep(ingestion_id=receipt.ingestion_id, lane=lane)
            )
        source = KnowledgeChunkSource(knowledge.queries)

        chunks = source.chunks_of(receipt.item_id, "v1")
        active_versions = source.active_versions()
        unpublished = knowledge.queries.count_unpublished_messages()
    finally:
        knowledge.close()

    assert chunks
    assert [chunk.order for chunk in chunks] == list(range(len(chunks)))
    assert {
        (chunk.owner_node_id, chunk.confidentiality, chunk.document_type, chunk.metadata)
        for chunk in chunks
    } == {(TEAM, ConfidentialityLevel.CONFIDENTIAL, "DOCX", (("project", "SP-12"),))}
    assert active_versions == [(receipt.item_id, "v1")]
    # The submission's text message, the chunking message and the indexing message.
    assert unpublished == 3


def test_node_confidentiality_and_edges_are_read_when_the_registry_is_imported(
    settings: Settings,
):
    organization = build_organization(settings)
    try:
        hierarchy = OrganizationNodeHierarchy(organization.hierarchy_queries)

        edges = hierarchy.hierarchy_edges()
        confidentiality = hierarchy.confidentiality_of(TEAM)
    finally:
        organization.close()

    assert (PLATFORM, TEAM) in edges
    assert confidentiality == ConfidentialityLevel.INTERNAL
