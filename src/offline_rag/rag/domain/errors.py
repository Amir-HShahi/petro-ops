"""Errors raised by the RAG Core domain."""

from offline_rag.shared_kernel.errors import DomainError


class QuestionEmptyError(DomainError):
    """A question for a grounded answer is blank (spec §8.4)."""

    code = "RAG_QUESTION_EMPTY"

    def __init__(self) -> None:
        """Create the error."""
        super().__init__("The question cannot be empty. Type a question and ask again.")


class FilterInvalidError(DomainError):
    """A retrieval filter cannot be applied, such as a date range that ends before it starts."""

    code = "RAG_FILTER_INVALID"

    def __init__(self, *, field: str, reason: str) -> None:
        """Create the error.

        Args:
            field: The filter that was rejected, such as `from_date`.
            reason: A short, user-facing reason, such as "is after to_date".
        """
        super().__init__(
            f"The filter '{field}' {reason}. Fix it and ask again.",
            details={"field": field, "reason": reason},
        )
