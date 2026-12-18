"""Chunks of KnowledgeItem versions read from the Knowledge Management context."""

import structlog

from offline_rag.knowledge.application.errors import KnowledgeItemNotFoundError
from offline_rag.knowledge.application.knowledge_ingestion_queries import (
    KnowledgeIngestionQueries,
)
from offline_rag.knowledge.domain.errors import KnowledgeVersionNotFoundError
from offline_rag.knowledge.domain.knowledge_chunk import KnowledgeChunk
from offline_rag.knowledge.domain.knowledge_item import KnowledgeItem
from offline_rag.knowledge.domain.knowledge_version import KnowledgeVersion
from offline_rag.knowledge.domain.source_reference import SourceReference
from offline_rag.knowledge.domain.version_tag import VersionTag
from offline_rag.rag.domain.chunk_to_index import ChunkToIndex
from offline_rag.rag.infrastructure.errors import KnowledgeUnavailableError
from offline_rag.shared_kernel.errors import InfrastructureError
from offline_rag.shared_kernel.metadata_record import MetadataRecord

log = structlog.get_logger()

# Knowledge Management has no query that lists every item yet, so the backfill
# finds the items through their ingestions. Every item gets one when submitted.
BACKFILL_INGESTION_SCAN_LIMIT = 1_000_000

_SCALAR_METADATA_FIELDS = (
    "domain",
    "subdomain",
    "project",
    "author",
    "document_type",
    "source_reliability",
)


class KnowledgeChunkSource:
    """Reads chunks and their item metadata through Knowledge Management's queries.

    RAG Core only needs what retrieval filters on, so each `KnowledgeChunk` is
    turned into a `ChunkToIndex` and Knowledge Management's errors into RAG errors.
    """

    def __init__(self, queries: KnowledgeIngestionQueries) -> None:
        """Read the chunks through `queries`."""
        self._queries = queries

    def chunks_of(self, knowledge_item_id: str, version_tag: str) -> list[ChunkToIndex]:
        """Return the chunks of the version in order; none when the item or version is missing.

        Raises:
            KnowledgeUnavailableError: The knowledge cannot be read.
        """
        try:
            item = self._queries.get_item(knowledge_item_id).item
            version = item.get_version(VersionTag(version_tag))
            chunks = self._queries.get_chunks(knowledge_item_id, version.version_tag).chunks
        except (KnowledgeItemNotFoundError, KnowledgeVersionNotFoundError):
            log.warning(
                "rag_chunk_source_version_missing",
                knowledge_item_id=knowledge_item_id,
                version_tag=version_tag,
            )
            return []
        except InfrastructureError as error:
            raise KnowledgeUnavailableError from error
        return [chunk_to_index(chunk, item=item, version=version) for chunk in chunks]

    def active_versions(self) -> list[tuple[str, str]]:
        """Return `(knowledge_item_id, version_tag)` of every item's active version, by item id.

        Raises:
            KnowledgeUnavailableError: The knowledge cannot be read.
        """
        try:
            summaries = self._queries.list_recent_ingestions(BACKFILL_INGESTION_SCAN_LIMIT)
            item_ids = sorted({summary.ingestion.item_id for summary in summaries})
            return [
                (item_id, self._queries.get_item(item_id).item.active_version.version_tag.value)
                for item_id in item_ids
            ]
        except InfrastructureError as error:
            raise KnowledgeUnavailableError from error


def chunk_to_index(
    chunk: KnowledgeChunk, *, item: KnowledgeItem, version: KnowledgeVersion
) -> ChunkToIndex:
    """Return the chunk with the item metadata retrieval filters on.

    The document type is the file format, such as `PDF`, because every version has
    one. The document date is the day the version was published, the only date
    Knowledge Management keeps.
    """
    reference = chunk.source_reference
    return ChunkToIndex(
        chunk_id=chunk.chunk_id,
        knowledge_item_id=item.item_id,
        version_tag=version.version_tag.value,
        order=chunk.order,
        text=chunk.text,
        token_count=chunk.token_count,
        heading_path=reference.heading_path,
        page_or_section=page_or_section(reference),
        owner_node_id=item.owner_node_id,
        confidentiality=item.scope.confidentiality,
        document_type=version.document_format.value.upper(),
        document_date=version.created_at.date(),
        metadata=metadata_pairs(version.metadata),
    )


def page_or_section(reference: SourceReference) -> str:
    """Return the pages of a chunk, such as `p. 4` or `pp. 4-6`; empty when it has none."""
    if reference.page_start is None:
        return ""
    if reference.page_end in (None, reference.page_start):
        return f"p. {reference.page_start}"
    return f"pp. {reference.page_start}-{reference.page_end}"


def metadata_pairs(metadata: MetadataRecord) -> tuple[tuple[str, str], ...]:
    """Return the single-valued metadata that is set, as `(name, value)` pairs.

    Lists such as tags are left out: the filters compare one value per name.
    """
    pairs = ((name, getattr(metadata, name)) for name in _SCALAR_METADATA_FIELDS)
    return tuple((name, value) for name, value in pairs if value)
