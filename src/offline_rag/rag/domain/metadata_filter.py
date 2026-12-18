"""Optional limits a question puts on the chunks it searches (spec §8.1 step 3)."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date

from offline_rag.rag.domain.errors import FilterInvalidError


@dataclass(frozen=True, kw_only=True, slots=True)
class MetadataFilter:
    """Keeps only chunks whose KnowledgeItem matches every limit that is set.

    Attributes:
        document_type: Required document type, such as `PDF`. None means any.
        from_date: Earliest document date, inclusive. None means no lower bound.
        to_date: Latest document date, inclusive. None means no upper bound.
        metadata_equals: Required metadata values as sorted `(name, value)` pairs.
            Use `of` to build it from a mapping.

    Raises:
        FilterInvalidError: The range ends before it starts, or a metadata name or
            value is blank.
    """

    document_type: str | None = None
    from_date: date | None = None
    to_date: date | None = None
    metadata_equals: tuple[tuple[str, str], ...] = ()

    def __post_init__(self) -> None:
        if self.from_date and self.to_date and self.from_date > self.to_date:
            raise FilterInvalidError(field="from_date", reason="is after to_date")
        if self.document_type is not None and not self.document_type.strip():
            raise FilterInvalidError(field="document_type", reason="is blank")
        for name, value in self.metadata_equals:
            if not name.strip() or not value.strip():
                raise FilterInvalidError(field="metadata", reason="has a blank name or value")
        object.__setattr__(self, "metadata_equals", tuple(sorted(self.metadata_equals)))

    @classmethod
    def of(
        cls,
        *,
        document_type: str | None = None,
        from_date: date | None = None,
        to_date: date | None = None,
        metadata: Mapping[str, str] | None = None,
    ) -> "MetadataFilter":
        """Build a filter, taking the metadata limits as a mapping."""
        return cls(
            document_type=document_type,
            from_date=from_date,
            to_date=to_date,
            metadata_equals=tuple((metadata or {}).items()),
        )

    @property
    def is_empty(self) -> bool:
        """Whether the filter limits nothing."""
        return (
            self.document_type is None
            and self.from_date is None
            and self.to_date is None
            and not self.metadata_equals
        )

    def matches(
        self,
        *,
        document_type: str | None,
        document_date: date | None,
        metadata: Mapping[str, str],
    ) -> bool:
        """Return whether an item with these values passes the filter.

        An item with no date fails a filter that has a date bound.
        """
        if self.document_type is not None and document_type != self.document_type:
            return False
        if self.from_date is not None and (document_date is None or document_date < self.from_date):
            return False
        if self.to_date is not None and (document_date is None or document_date > self.to_date):
            return False
        return all(metadata.get(name) == value for name, value in self.metadata_equals)
