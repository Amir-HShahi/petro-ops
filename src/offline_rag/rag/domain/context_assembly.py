"""Builds the labelled knowledge section of the answer prompt."""

from collections.abc import Sequence
from dataclasses import dataclass

from offline_rag.rag.domain.ranking import chunk_sort_key
from offline_rag.rag.domain.retrieved_chunk import RetrievedChunk


@dataclass(frozen=True, slots=True)
class ContextPassage:
    """One numbered chunk in the context.

    Attributes:
        number: Its `[n]` label, starting at 1.
        chunk: The chunk.
    """

    number: int
    chunk: RetrievedChunk

    @property
    def label(self) -> str:
        """The label line prompt `question_answering` v2 tells the model to copy."""
        return (
            f"[{self.number}] knowledge_item_id={self.chunk.knowledge_item_id} "
            f"version={self.chunk.version_tag} page_or_section={self.chunk.page_or_section}"
        )

    def render(self) -> str:
        """Return the label line followed by the chunk text."""
        return f"{self.label}\n{self.chunk.text}"


@dataclass(frozen=True, slots=True)
class AssembledContext:
    """The passages given to the model.

    Attributes:
        passages: In prompt order: items by their best score, then chunks by order.
    """

    passages: tuple[ContextPassage, ...]

    @property
    def is_empty(self) -> bool:
        """Whether no chunk made it into the context."""
        return not self.passages

    @property
    def token_count(self) -> int:
        """Tokens of all chunk texts, labels not counted."""
        return sum(passage.chunk.token_count for passage in self.passages)

    def render(self) -> str:
        """Return the text that goes in the prompt's `{context}` variable."""
        return "\n\n".join(passage.render() for passage in self.passages)

    def contains_source(self, *, knowledge_item_id: str, version_tag: str) -> bool:
        """Return whether a passage comes from this item and version."""
        return any(
            passage.chunk.knowledge_item_id == knowledge_item_id
            and passage.chunk.version_tag == version_tag
            for passage in self.passages
        )


class ContextAssembler:
    """Picks the best chunks that fit a token budget and numbers them."""

    def __init__(self, *, max_tokens: int) -> None:
        """Create the assembler.

        Args:
            max_tokens: Budget for the chunk texts, as `RAG_CONTEXT_MAX_TOKENS`.

        Raises:
            ValueError: The budget is negative.
        """
        if max_tokens < 0:
            msg = f"max_tokens must not be negative, got {max_tokens}."
            raise ValueError(msg)
        self._max_tokens = max_tokens

    def assemble(self, chunks: Sequence[RetrievedChunk]) -> AssembledContext:
        """Build the context from chunks that carry their fused score.

        Chunks with the same text fingerprint count once, the best scored first. A
        chunk that does not fit the remaining budget is skipped whole, and smaller
        ones after it may still fit.
        """
        selected: list[RetrievedChunk] = []
        fingerprints: set[str] = set()
        used_tokens = 0
        for chunk in sorted(chunks, key=chunk_sort_key):
            if chunk.text_fingerprint in fingerprints:
                continue
            if used_tokens + chunk.token_count > self._max_tokens:
                continue
            fingerprints.add(chunk.text_fingerprint)
            used_tokens += chunk.token_count
            selected.append(chunk)

        best_by_source: dict[tuple[str, str], float] = {}
        for chunk in selected:
            source = (chunk.knowledge_item_id, chunk.version_tag)
            best_by_source[source] = max(
                best_by_source.get(source, chunk.score.value), chunk.score.value
            )

        grouped = sorted(
            selected,
            key=lambda chunk: (
                -best_by_source[(chunk.knowledge_item_id, chunk.version_tag)],
                chunk.knowledge_item_id,
                chunk.version_tag,
                chunk.order,
                chunk.chunk_id,
            ),
        )
        return AssembledContext(
            tuple(ContextPassage(number, chunk) for number, chunk in enumerate(grouped, start=1))
        )
