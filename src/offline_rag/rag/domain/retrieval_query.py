"""The normalized question a retrieval runs for (spec §8.1)."""

from dataclasses import dataclass

from offline_rag.rag.domain.errors import QuestionEmptyError


@dataclass(frozen=True, slots=True)
class RetrievalQuery:
    """A question with its whitespace collapsed, so equal questions search the same way.

    Attributes:
        text: The question, trimmed and with every run of whitespace turned into one space.

    Raises:
        QuestionEmptyError: The question has no visible text.
    """

    text: str

    def __post_init__(self) -> None:
        normalized = " ".join(self.text.split())
        if not normalized:
            raise QuestionEmptyError
        object.__setattr__(self, "text", normalized)

    def __str__(self) -> str:
        return self.text
