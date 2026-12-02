"""A chunk of a KnowledgeItem version, ready to be embedded and stored for retrieval."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date

from offline_rag.shared_kernel.confidentiality_level import ConfidentialityLevel
from offline_rag.shared_kernel.node_identifier import NodeIdentifier

Embedding = tuple[float, ...]


@dataclass(frozen=True, kw_only=True, slots=True)
class ChunkToIndex:
    """A KnowledgeChunk with the item metadata retrieval filters on.

    Attributes:
        chunk_id: Stable id of the chunk.
        knowledge_item_id: The KnowledgeItem it belongs to.
        version_tag: The version of the item.
        order: Position within the version, starting at 0.
        text: The chunk text.
        token_count: Tokens in `text`.
        heading_path: Headings above the text, outermost first.
        page_or_section: Where the text is, such as `p. 4`. Empty when unknown.
        owner_node_id: The Node that owns the item.
        confidentiality: The confidentiality level of the item.
        document_type: The document type of the item, such as `PDF`.
        document_date: The date of the document, when known.
        metadata: Other metadata of the item as `(name, value)` pairs, for equality filters.
    """

    chunk_id: str
    knowledge_item_id: str
    version_tag: str
    order: int
    text: str
    token_count: int
    heading_path: tuple[str, ...] = ()
    page_or_section: str = ""
    owner_node_id: NodeIdentifier
    confidentiality: ConfidentialityLevel
    document_type: str | None = None
    document_date: date | None = None
    metadata: tuple[tuple[str, str], ...] = ()

    @property
    def metadata_by_name(self) -> Mapping[str, str]:
        """The metadata pairs as a mapping."""
        return dict(self.metadata)
