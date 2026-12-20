"""JSON bodies and commands shared by the RAG Core CLI and API (ADR 0016)."""

from collections.abc import Mapping
from typing import Any

from offline_rag.rag.application.commands import RequestGroundedAnswer
from offline_rag.rag.domain.grounded_answer import GroundedAnswer
from offline_rag.rag.domain.metadata_filter import MetadataFilter
from offline_rag.rag.interface.errors import parse_filter_date
from offline_rag.shared_kernel.node_identifier import NodeIdentifier


def grounded_answer_command(
    *,
    node_id: str,
    question: str,
    document_type: str | None = None,
    from_date: str | None = None,
    to_date: str | None = None,
    metadata: Mapping[str, str] | None = None,
) -> RequestGroundedAnswer:
    """Build the command from the values typed in the CLI or sent to the API.

    Raises:
        FilterInvalidError: A date is not a date, or a filter cannot be applied.
    """
    return RequestGroundedAnswer(
        node_id=NodeIdentifier(node_id),
        question=question,
        filters=MetadataFilter.of(
            document_type=document_type,
            from_date=parse_filter_date("from_date", from_date),
            to_date=parse_filter_date("to_date", to_date),
            metadata=metadata,
        ),
    )


def grounded_answer_body(answer: GroundedAnswer) -> dict[str, Any]:
    """Return the answer in the shape of `POST /rag/answers` (plan decision 8)."""
    return {
        "answer": answer.answer,
        "is_knowledge_sufficient": answer.is_knowledge_sufficient,
        "missing_information": answer.missing_information,
        "citations": [
            {
                "knowledge_item_id": citation.knowledge_item_id,
                "version": citation.version,
                "page_or_section": citation.page_or_section,
                "quote": citation.quote,
            }
            for citation in answer.citations
        ],
        "retrieved_chunk_count": answer.retrieved_chunk_count,
    }


def index_status_body(indexed_chunk_count: int) -> dict[str, Any]:
    """Return the body of `GET /rag/index-status`."""
    return {"indexed_chunk_count": indexed_chunk_count}
