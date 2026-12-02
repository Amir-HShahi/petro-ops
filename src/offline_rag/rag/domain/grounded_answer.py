"""An answer with the sources it cites (spec §8.1 step 10, §8.4)."""

from dataclasses import dataclass, replace

from offline_rag.rag.domain.context_assembly import AssembledContext

INSUFFICIENT_KNOWLEDGE_MESSAGE = (
    "No stored knowledge matches this question. Add related documents or ask in another way."
)


@dataclass(frozen=True, kw_only=True, slots=True)
class Citation:
    """A pointer to the passage a claim comes from.

    Attributes:
        knowledge_item_id: The KnowledgeItem cited.
        version: The version tag of the item.
        page_or_section: Where in the item, copied from the passage label.
        quote: A short exact quote from the passage.
    """

    knowledge_item_id: str
    version: str
    page_or_section: str
    quote: str


@dataclass(frozen=True, kw_only=True, slots=True)
class GroundedAnswer:
    """What the system answers, and the sources it used.

    Attributes:
        answer: The answer text.
        is_knowledge_sufficient: False when the knowledge did not answer the question.
        missing_information: What is missing. Empty when the knowledge is sufficient.
        citations: Sources of the claims.
        retrieved_chunk_count: Chunks that were in the context.
    """

    answer: str
    is_knowledge_sufficient: bool
    missing_information: str
    citations: tuple[Citation, ...] = ()
    retrieved_chunk_count: int = 0

    @classmethod
    def insufficient(cls) -> "GroundedAnswer":
        """Return the answer for a question that found no chunks, with no model call."""
        return cls(
            answer="",
            is_knowledge_sufficient=False,
            missing_information=INSUFFICIENT_KNOWLEDGE_MESSAGE,
        )

    def without_citations_outside(
        self, context: AssembledContext
    ) -> tuple["GroundedAnswer", tuple[Citation, ...]]:
        """Drop citations the context does not support.

        A citation stays when a passage has the same `knowledge_item_id` and
        `version`. The page or section is not compared, because the model copies
        it as free text and a small slip must not hide a real source.

        Returns:
            The answer with its supported citations, and the citations dropped so
            the caller can log them.
        """
        kept = tuple(
            citation
            for citation in self.citations
            if context.contains_source(
                knowledge_item_id=citation.knowledge_item_id, version_tag=citation.version
            )
        )
        dropped = tuple(citation for citation in self.citations if citation not in kept)
        return replace(self, citations=kept), dropped
