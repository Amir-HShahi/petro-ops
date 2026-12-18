"""A chunk a search found, with how well it matched."""

import hashlib
import math
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class SimilarityScore:
    """How well a chunk matches a query. Higher is better, on one scale for every search.

    Raises:
        ValueError: The value is not a finite number.
    """

    value: float

    def __post_init__(self) -> None:
        if not math.isfinite(self.value):
            msg = f"A similarity score must be a finite number, got {self.value}."
            raise ValueError(msg)


@dataclass(frozen=True, kw_only=True, slots=True)
class RetrievedChunk:
    """One chunk of an active KnowledgeItem version, as retrieval returns it.

    Attributes:
        chunk_id: Stable id of the chunk.
        knowledge_item_id: The KnowledgeItem it belongs to.
        version_tag: The version of the item.
        order: Position of the chunk within its version, starting at 0.
        page_or_section: Where the text is, such as `p. 4`. Empty when unknown.
        text: The chunk text.
        token_count: Tokens in `text`.
        score: How well the chunk matched. After fusion, the fused score.
    """

    chunk_id: str
    knowledge_item_id: str
    version_tag: str
    order: int
    page_or_section: str
    text: str
    token_count: int
    score: SimilarityScore

    @property
    def text_fingerprint(self) -> str:
        """A hash of the text with case and whitespace ignored, to spot identical chunks."""
        normalized = " ".join(self.text.casefold().split())
        return hashlib.sha256(normalized.encode()).hexdigest()
