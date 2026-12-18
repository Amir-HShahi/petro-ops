"""RAG Core routes for the pipeline page (ADR 0016).

The routes call the same handler as the `rag` CLI and return the same bodies. Errors
are raised as project errors; the app that mounts the router turns them into
Problem Details (ADR 0011).
"""

from dataclasses import dataclass
from typing import Any, Protocol

from fastapi import APIRouter
from pydantic import BaseModel, Field

from offline_rag.rag.application.request_grounded_answer import RequestGroundedAnswerHandler
from offline_rag.rag.interface.response_bodies import (
    grounded_answer_body,
    grounded_answer_command,
    index_status_body,
)


class IndexStatusReader(Protocol):
    """Counts the chunks in the index; the `VectorIndex` adapter satisfies it."""

    def indexed_chunk_total(self) -> int:
        """Return how many chunks are indexed, over all items and versions."""
        ...


@dataclass(frozen=True, kw_only=True)
class RagRouteHandlers:
    """The RAG Core use case and reader the routes call."""

    request_answer: RequestGroundedAnswerHandler
    index_status: IndexStatusReader


class AnswerFiltersRequest(BaseModel):
    """The `filters` of `POST /rag/answers`. Dates are checked by the use case's rules."""

    document_type: str | None = None
    from_date: str | None = None
    to_date: str | None = None
    metadata: dict[str, str] = Field(default_factory=dict)


class AnswerRequest(BaseModel):
    """The body of `POST /rag/answers`."""

    node_id: str
    question: str
    filters: AnswerFiltersRequest = Field(default_factory=AnswerFiltersRequest)


def create_rag_router(handlers: RagRouteHandlers) -> APIRouter:
    """Return the routes over the RAG Core use cases."""
    router = APIRouter(prefix="/rag", tags=["rag"])

    @router.post("/answers")
    def request_answer(request: AnswerRequest) -> dict[str, Any]:
        """Answer a question for a Node from the knowledge it may see."""
        command = grounded_answer_command(
            node_id=request.node_id,
            question=request.question,
            document_type=request.filters.document_type,
            from_date=request.filters.from_date,
            to_date=request.filters.to_date,
            metadata=request.filters.metadata,
        )
        return grounded_answer_body(handlers.request_answer.answer(command))

    @router.get("/index-status")
    def index_status() -> dict[str, Any]:
        """Return how many chunks are indexed."""
        return index_status_body(handlers.index_status.indexed_chunk_total())

    return router
