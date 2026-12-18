"""Inputs of the RAG Core use cases."""

from dataclasses import dataclass, field

from offline_rag.rag.domain.metadata_filter import MetadataFilter
from offline_rag.shared_kernel.node_identifier import NodeIdentifier


@dataclass(frozen=True, kw_only=True)
class IndexKnowledgeChunks:
    """Embed and store the chunks of one KnowledgeItem version for retrieval.

    Attributes:
        knowledge_item_id: The KnowledgeItem.
        version_tag: The version whose chunks are indexed.
    """

    knowledge_item_id: str
    version_tag: str


@dataclass(frozen=True, kw_only=True)
class RequestGroundedAnswer:
    """Answer a question for a Node from the knowledge it may see (spec §8.1).

    Attributes:
        node_id: The Node that asks.
        question: The question as typed. It may be blank, which the use case rejects.
        filters: Optional limits on the chunks searched.
    """

    node_id: NodeIdentifier
    question: str
    filters: MetadataFilter = field(default_factory=MetadataFilter)
