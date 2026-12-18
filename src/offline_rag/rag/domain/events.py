"""Domain events of RAG Core."""

from dataclasses import dataclass

from offline_rag.shared_kernel.domain_event import DomainEvent


@dataclass(frozen=True, kw_only=True)
class KnowledgeChunksIndexed(DomainEvent):
    """The chunks of one KnowledgeItem version were embedded and stored for retrieval.

    Attributes:
        knowledge_item_id: The KnowledgeItem.
        version_tag: The version whose chunks were indexed.
        chunk_count: How many chunks the index now holds for this version.
    """

    knowledge_item_id: str
    version_tag: str
    chunk_count: int
