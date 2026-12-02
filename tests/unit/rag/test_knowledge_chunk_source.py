from datetime import UTC, date, datetime

import pytest
from tests.fakes.knowledge import (
    FakeIngestionQueueMonitor,
    FakeNodeDirectory,
    InMemoryExtractedContentRepository,
    InMemoryKnowledgeChunkRepository,
    InMemoryKnowledgeIngestionRepository,
    InMemoryKnowledgeItemRepository,
    InMemoryOutbox,
)

from offline_rag.knowledge.application.knowledge_ingestion_queries import (
    KnowledgeIngestionQueries,
)
from offline_rag.knowledge.domain.document_format import DocumentFormat
from offline_rag.knowledge.domain.knowledge_chunk import KnowledgeChunk, chunk_id_for
from offline_rag.knowledge.domain.knowledge_ingestion import KnowledgeIngestion
from offline_rag.knowledge.domain.knowledge_item import KnowledgeItem
from offline_rag.knowledge.domain.knowledge_scope import ConfidentialityLevel, KnowledgeScope
from offline_rag.knowledge.domain.source_reference import SourceReference
from offline_rag.knowledge.domain.version_tag import VersionTag
from offline_rag.knowledge.infrastructure.errors import KnowledgeStorageError
from offline_rag.rag.domain.chunk_to_index import ChunkToIndex
from offline_rag.rag.infrastructure.errors import KnowledgeUnavailableError
from offline_rag.rag.infrastructure.knowledge_chunk_source import (
    KnowledgeChunkSource,
    metadata_pairs,
    page_or_section,
)
from offline_rag.shared_kernel.metadata_record import MetadataRecord
from offline_rag.shared_kernel.node_identifier import NodeIdentifier

SUBMITTED_AT = datetime(2026, 10, 1, 9, 0, tzinfo=UTC)
PUBLISHED_AT = datetime(2026, 11, 4, 9, 0, tzinfo=UTC)
V1 = VersionTag("v1")
V2 = VersionTag("v2")
TEAM = NodeIdentifier("sp12_inspection_team")
V2_METADATA = MetadataRecord(project="SP-12", author="", tags=("riser",), document_type="report")


def _chunk(item_id: str, version_tag: VersionTag, order: int, pages: tuple[int, int]):
    return KnowledgeChunk(
        chunk_id=chunk_id_for(item_id, version_tag, order),
        source_reference=SourceReference(
            item_id=item_id,
            version_tag=version_tag,
            heading_path=("3. Findings",),
            page_start=pages[0],
            page_end=pages[1],
        ),
        order=order,
        text=f"Riser R-3 wall loss, part {order}.",
        token_count=7,
        first_block_order=order,
        last_block_order=order,
        metadata=MetadataRecord(),
    )


@pytest.fixture
def items() -> InMemoryKnowledgeItemRepository:
    repository = InMemoryKnowledgeItemRepository()
    item = KnowledgeItem.submit(
        item_id="ki-1",
        owner_node_id=TEAM,
        scope=KnowledgeScope(confidentiality=ConfidentialityLevel.CONFIDENTIAL),
        metadata=MetadataRecord(),
        source_file_name="survey.docx",
        source_file_reference="stored-1.docx",
        document_format=DocumentFormat.DOCX,
        content_hash="hash-1",
        submitted_at=SUBMITTED_AT,
    )
    item.publish_version(
        source_file_name="survey.pdf",
        source_file_reference="stored-2.pdf",
        document_format=DocumentFormat.PDF,
        content_hash="hash-2",
        metadata=V2_METADATA,
        change_reason="Repeat survey.",
        published_at=PUBLISHED_AT,
    )
    repository.add(item)
    return repository


def _queries(
    items: InMemoryKnowledgeItemRepository, chunks: InMemoryKnowledgeChunkRepository
) -> KnowledgeIngestionQueries:
    ingestions = InMemoryKnowledgeIngestionRepository(items)
    for ingestion_id, version_tag in (("ing-1", V1), ("ing-2", V2), ("ing-3", V2)):
        ingestions.ingestions[ingestion_id] = KnowledgeIngestion.queue(
            ingestion_id=ingestion_id,
            item_id="ki-1",
            version_tag=version_tag,
            queued_at=PUBLISHED_AT,
        )
    return KnowledgeIngestionQueries(
        ingestion_repository=ingestions,
        repository=items,
        extracted_content_repository=InMemoryExtractedContentRepository(),
        chunk_repository=chunks,
        duplicate_flag_repository=ingestions.flag_repository,
        outbox=InMemoryOutbox(ingestions),
        node_directory=FakeNodeDirectory([TEAM.value]),
        queue_monitor=FakeIngestionQueueMonitor([]),
    )


@pytest.fixture
def chunk_repository(items: InMemoryKnowledgeItemRepository) -> InMemoryKnowledgeChunkRepository:
    return InMemoryKnowledgeChunkRepository(items)


@pytest.fixture
def source(
    items: InMemoryKnowledgeItemRepository, chunk_repository: InMemoryKnowledgeChunkRepository
) -> KnowledgeChunkSource:
    return KnowledgeChunkSource(_queries(items, chunk_repository))


def test_chunks_carry_item_metadata_in_order_when_the_version_was_chunked(
    source: KnowledgeChunkSource, chunk_repository: InMemoryKnowledgeChunkRepository
):
    chunk_repository.replace(
        "ki-1", V2, [_chunk("ki-1", V2, 0, (4, 4)), _chunk("ki-1", V2, 1, (4, 6))]
    )

    chunks = source.chunks_of("ki-1", "v2")

    assert chunks[0] == ChunkToIndex(
        chunk_id="ki-1/v2/0",
        knowledge_item_id="ki-1",
        version_tag="v2",
        order=0,
        text="Riser R-3 wall loss, part 0.",
        token_count=7,
        heading_path=("3. Findings",),
        page_or_section="p. 4",
        owner_node_id=TEAM,
        confidentiality=ConfidentialityLevel.CONFIDENTIAL,
        document_type="PDF",
        document_date=date(2026, 11, 4),
        metadata=(("project", "SP-12"), ("document_type", "report")),
    )
    assert [chunk.page_or_section for chunk in chunks] == ["p. 4", "pp. 4-6"]


def test_chunks_of_an_older_version_use_that_versions_format_and_date_when_asked(
    source: KnowledgeChunkSource, chunk_repository: InMemoryKnowledgeChunkRepository
):
    chunk_repository.replace("ki-1", V1, [_chunk("ki-1", V1, 0, (1, 1))])

    (chunk,) = source.chunks_of("ki-1", "v1")

    assert (chunk.version_tag, chunk.document_type, chunk.document_date, chunk.metadata) == (
        "v1",
        "DOCX",
        date(2026, 10, 1),
        (),
    )


@pytest.mark.parametrize(
    ("item_id", "version_tag"), [("ki-1", "v2"), ("ki-404", "v1"), ("ki-1", "v9")]
)
def test_chunks_are_empty_when_the_version_has_none_or_does_not_exist(
    source: KnowledgeChunkSource, item_id: str, version_tag: str
):
    assert source.chunks_of(item_id, version_tag) == []


def test_active_versions_list_each_item_once_with_its_active_version_when_backfilling(
    source: KnowledgeChunkSource,
):
    assert source.active_versions() == [("ki-1", "v2")]


class _UnreachableItemRepository(InMemoryKnowledgeItemRepository):
    def get_by_id(self, item_id: str) -> KnowledgeItem:
        operation = "get_by_id"
        raise KnowledgeStorageError(operation)


@pytest.mark.parametrize(
    "read",
    [lambda source: source.chunks_of("ki-1", "v2"), lambda source: source.active_versions()],
    ids=["chunks_of", "active_versions"],
)
def test_reads_fail_with_a_rag_error_when_knowledge_storage_is_down(read):
    unreachable = _UnreachableItemRepository()
    source = KnowledgeChunkSource(
        _queries(unreachable, InMemoryKnowledgeChunkRepository(unreachable))
    )

    with pytest.raises(KnowledgeUnavailableError) as caught:
        read(source)

    assert caught.value.code == "RAG_KNOWLEDGE_UNAVAILABLE"
    assert isinstance(caught.value.__cause__, KnowledgeStorageError)


@pytest.mark.parametrize(
    ("pages", "expected"),
    [((4, 4), "p. 4"), ((4, None), "p. 4"), ((4, 6), "pp. 4-6"), ((None, None), "")],
)
def test_place_is_the_pages_when_a_chunk_has_them(
    pages: tuple[int | None, int | None], expected: str
):
    reference = SourceReference(
        item_id="ki-1",
        version_tag=V1,
        heading_path=("3. Findings",),
        page_start=pages[0],
        page_end=pages[1],
    )

    assert page_or_section(reference) == expected


def test_metadata_pairs_leave_out_empty_and_list_fields_when_built():
    metadata = MetadataRecord(
        domain="integrity", author="", tags=("riser",), source_reliability="high"
    )

    assert metadata_pairs(metadata) == (("domain", "integrity"), ("source_reliability", "high"))
