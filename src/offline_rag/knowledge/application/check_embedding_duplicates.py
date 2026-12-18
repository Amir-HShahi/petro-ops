"""Use case: flag duplicates from chunk embeddings, a second source next to the lexical check.

The lexical check runs in the chunking step and compares word shingles. This one
runs after RAG Core has indexed a version and compares embeddings, so it also
finds text that was reworded. Its flags are stored apart from the lexical ones,
so each check replaces only its own (ADR 0010, ADR 0014).
"""

from collections.abc import Sequence
from typing import Protocol

import structlog

from offline_rag.knowledge.application.commands import (
    CheckEmbeddingDuplicates,
    EmbeddingSimilarity,
)
from offline_rag.knowledge.application.duplicate_checks import duplicate_detected_events
from offline_rag.knowledge.application.ports import Clock, EventPublisher
from offline_rag.knowledge.domain.duplicate_detection import (
    DuplicateComparison,
    DuplicateDetector,
    DuplicateFlag,
    VersionFingerprint,
)
from offline_rag.knowledge.domain.version_tag import VersionTag
from offline_rag.shared_kernel.metadata_record import MetadataRecord
from offline_rag.shared_kernel.node_identifier import NodeIdentifier

_log = structlog.get_logger()


# TODO(phase 8 wave 4): move to ports.py; another task owned that file in wave 3.
class EmbeddingDuplicateFlagRepository(Protocol):
    """Stores the DuplicateFlags found from embeddings, apart from the lexical ones."""

    def replace_embedding_flags(
        self, item_id: str, version_tag: VersionTag, flags: Sequence[DuplicateFlag]
    ) -> None:
        """Store the embedding flags of a version, replacing only its earlier embedding flags."""
        ...

    def list_embedding_flags(self, item_id: str, version_tag: VersionTag) -> list[DuplicateFlag]:
        """Return the embedding flags of a version, ordered by the item each one names."""
        ...


class CheckEmbeddingDuplicatesHandler:
    """Runs the DuplicateDetector on embedding similarities and stores the flags.

    A chunk counts as repeating the other item from `duplicate_from_similarity`,
    and towards an ambiguous overlap from `overlap_from_similarity`. A version is
    flagged when at least `min_chunk_share` of its chunks reach one of them. Like
    every duplicate flag, it is a finding only: both items are kept.
    """

    def __init__(
        self,
        *,
        flag_repository: EmbeddingDuplicateFlagRepository,
        clock: Clock,
        event_publisher: EventPublisher,
        duplicate_from_similarity: float,
        overlap_from_similarity: float,
        min_chunk_share: float,
    ) -> None:
        """Create the handler.

        Args:
            flag_repository: Where the embedding flags go.
            clock: Dates the `DuplicateDetected` events.
            event_publisher: Receives `DuplicateDetected` for each new flag.
            duplicate_from_similarity: Cosine similarity, from 0 to 1, from which a
                chunk repeats the other item (`EMBEDDING_DUPLICATE_FROM_SIMILARITY`).
            overlap_from_similarity: Lower cosine similarity from which a chunk counts
                towards an ambiguous overlap (`EMBEDDING_OVERLAP_FROM_SIMILARITY`).
            min_chunk_share: Share of the chunks, from 0 to 1, that must reach a
                threshold for a flag (`OVERLAP_MIN_CHUNK_SHARE`).
        """
        self._flag_repository = flag_repository
        self._clock = clock
        self._event_publisher = event_publisher
        self._detector = DuplicateDetector(
            overlap_chunk_similarity=duplicate_from_similarity,
            ambiguous_from_similarity=overlap_from_similarity,
            min_chunk_share=min_chunk_share,
        )

    def __call__(self, command: CheckEmbeddingDuplicates) -> tuple[DuplicateFlag, ...]:
        """Replace the embedding flags of the version and return them.

        Running it again with the same similarities changes nothing and publishes
        no event.
        """
        candidate = _similarity_only_fingerprint(
            command.item_id, command.version_tag, command.owner_node_id
        )
        comparisons = [_comparison(similarity) for similarity in command.similarities]
        flags = self._detector.detect(candidate, comparisons)

        stored_before = self._flag_repository.list_embedding_flags(
            command.item_id, command.version_tag
        )
        self._flag_repository.replace_embedding_flags(command.item_id, command.version_tag, flags)
        new_flags = [flag for flag in flags if flag not in stored_before]
        if new_flags:
            self._event_publisher.publish(
                duplicate_detected_events(new_flags, occurred_at=self._clock.now())
            )
        _log.info(
            "embedding_duplicates_checked",
            item_id=command.item_id,
            version_tag=command.version_tag.value,
            node_id=command.owner_node_id.value,
            compared_version_count=len(comparisons),
            flag_count=len(flags),
            new_flag_count=len(new_flags),
        )
        return flags


def _comparison(similarity: EmbeddingSimilarity) -> DuplicateComparison:
    return DuplicateComparison(
        existing=_similarity_only_fingerprint(
            similarity.existing_item_id,
            similarity.existing_version_tag,
            similarity.existing_owner_node_id,
        ),
        chunk_similarities=similarity.chunk_similarities,
    )


def _similarity_only_fingerprint(
    item_id: str, version_tag: VersionTag, owner_node_id: NodeIdentifier
) -> VersionFingerprint:
    # The hash rules (exact, near, metadata variant) belong to the lexical check.
    # A hash unique to each version keeps the detector to the similarity rules here.
    return VersionFingerprint(
        item_id=item_id,
        version_tag=version_tag,
        owner_node_id=owner_node_id,
        content_hash=f"embedding-only:{item_id}:{version_tag.value}",
        normalized_text_hash=None,
        metadata=MetadataRecord(),
    )
