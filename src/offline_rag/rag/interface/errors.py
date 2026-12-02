"""Error bodies and parsing for the RAG Core entry points.

The Problem Details builders mirror `knowledge/interface/problem_details.py`, which
RAG may not import (import-linter). The API gets its bodies from the app that mounts
the router; only the CLI uses these. Moving both to the shared kernel would remove
the copy.
"""

from datetime import date
from typing import Any

from offline_rag.rag.domain.errors import FilterInvalidError
from offline_rag.shared_kernel.errors import (
    DomainError,
    InfrastructureError,
    NotFoundError,
    ProjectError,
)

UNEXPECTED_CODE = "UNEXPECTED_ERROR"
_UNEXPECTED_STATUS = 500

# Every RAG_* code of docs/errors.md maps through its category: the domain codes
# (question empty, filter invalid) to 422, RAG_NODE_NOT_FOUND to 404 and the
# infrastructure codes to 503.
_STATUS_BY_CATEGORY: dict[type[ProjectError], int] = {
    DomainError: 422,
    NotFoundError: 404,
    InfrastructureError: 503,
}

_TITLE_BY_STATUS = {
    404: "Not found",
    422: "Request breaks a rule",
    500: "Unexpected error",
    503: "Service unavailable",
}


def problem_from_error(error: ProjectError, *, request_id: str) -> dict[str, Any]:
    """Return the RFC 9457 Problem Details body for a project error."""
    status = _STATUS_BY_CATEGORY.get(error.category, _UNEXPECTED_STATUS)
    return {
        "type": error.code,
        "title": _TITLE_BY_STATUS[status],
        "status": status,
        "detail": error.message,
        "request_id": request_id,
        "details": dict(error.details),
    }


def problem_for_unexpected_error(*, request_id: str) -> dict[str, Any]:
    """Return the Problem Details body for an error that is not a project error."""
    return {
        "type": UNEXPECTED_CODE,
        "title": _TITLE_BY_STATUS[_UNEXPECTED_STATUS],
        "status": _UNEXPECTED_STATUS,
        "detail": "Something went wrong inside the core. Report it with the request id.",
        "request_id": request_id,
        "details": {},
    }


def parse_filter_date(field: str, text: str | None) -> date | None:
    """Return the date typed for a filter, or None when none was typed.

    Raises:
        FilterInvalidError: The text is not an ISO date such as `2026-01-31`.
    """
    if text is None or not text.strip():
        return None
    try:
        return date.fromisoformat(text.strip())
    except ValueError:
        raise FilterInvalidError(field=field, reason="is not a date like 2026-01-31") from None
