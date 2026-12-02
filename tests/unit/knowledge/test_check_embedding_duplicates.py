from collections.abc import Sequence

import pytest
from hypothesis import given
from hypothesis import strategies as st
from tests.fakes.knowledge import FakeClock, InMemoryEventPublisher

from offline_rag.knowledge.application.check_embedding_duplicates import (
    CheckEmbeddingDuplicatesHandler,
    EmbeddingDuplicateFlagRepository,
)
from offline_rag.knowledge.application.commands import (
    CheckEmbeddingDuplicates,
    EmbeddingSimilarity,
)
from offline_rag.knowledge.domain.duplicate_detection import DuplicateFlag, DuplicateKind
from offline_rag.knowledge.domain.events import DuplicateDetected
from offline_rag.knowledge.domain.version_tag import VersionTag
from offline_rag.shared_kernel.node_identifier import NodeIdentifier

TEAM = NodeIdentifier("sp12_inspection_team")
OTHER_TEAM = NodeIdentifier("sp13_inspection_team")
V1, V2 = VersionTag("v1"), VersionTag("v2")


class InMemoryEmbeddingDuplicateFlagRepository:
    def __init__(self) -> None:
        self.flags: dict[tuple[str, VersionTag], list[DuplicateFlag]] = {}

    def replace_embedding_flags(
        self, item_id: str, version_tag: VersionTag, flags: Sequence[DuplicateFlag]
    ) -> None:
        self.flags[(item_id, version_tag)] = list(flags)

    def list_embedding_flags(self, item_id: str, version_tag: VersionTag) -> list[DuplicateFlag]:
        return list(self.flags.get((item_id, version_tag), []))


@pytest.fixture
def repository() -> InMemoryEmbeddingDuplicateFlagRepository:
    return InMemoryEmbeddingDuplicateFlagRepository()


@pytest.fixture
def publisher() -> InMemoryEventPublisher:
    return InMemoryEventPublisher()


@pytest.fixture
def handler(
    repository: InMemoryEmbeddingDuplicateFlagRepository, publisher: InMemoryEventPublisher
) -> CheckEmbeddingDuplicatesHandler:
    port: EmbeddingDuplicateFlagRepository = repository
    return CheckEmbeddingDuplicatesHandler(
        flag_repository=port,
        clock=FakeClock(),
        event_publisher=publisher,
        duplicate_from_similarity=0.95,
        overlap_from_similarity=0.85,
        min_chunk_share=0.5,
    )


def _check(*similarities: EmbeddingSimilarity) -> CheckEmbeddingDuplicates:
    return CheckEmbeddingDuplicates(
        item_id="ki-new", version_tag=V1, owner_node_id=TEAM, similarities=similarities
    )


def _similar(
    item_id: str, *scores: float, owner: NodeIdentifier = TEAM, version: VersionTag = V2
) -> EmbeddingSimilarity:
    return EmbeddingSimilarity(
        existing_item_id=item_id,
        existing_version_tag=version,
        existing_owner_node_id=owner,
        chunk_similarities=scores,
    )


def test_flags_an_overlap_when_enough_chunks_reach_the_duplicate_threshold(
    handler: CheckEmbeddingDuplicatesHandler,
    repository: InMemoryEmbeddingDuplicateFlagRepository,
) -> None:
    flags = handler(_check(_similar("ki-old", 0.97, 0.96, 0.0, 0.1)))

    assert flags == (
        DuplicateFlag(
            item_id="ki-new",
            version_tag=V1,
            kind=DuplicateKind.OVERLAP,
            existing_item_id="ki-old",
            existing_version_tag=V2,
            score=0.5,
            is_ambiguous=False,
        ),
    )
    assert repository.list_embedding_flags("ki-new", V1) == list(flags)


def test_flags_an_ambiguous_overlap_when_chunks_only_reach_the_overlap_threshold(
    handler: CheckEmbeddingDuplicatesHandler,
) -> None:
    flags = handler(_check(_similar("ki-old", 0.9, 0.88, 0.0)))

    assert [(flag.kind, flag.is_ambiguous) for flag in flags] == [(DuplicateKind.OVERLAP, True)]
    assert flags[0].score == pytest.approx(2 / 3)


def test_raises_no_flag_when_too_few_chunks_are_close(
    handler: CheckEmbeddingDuplicatesHandler,
) -> None:
    assert handler(_check(_similar("ki-old", 0.99, 0.0, 0.0))) == ()


def test_never_flags_an_item_of_another_node_when_its_chunks_are_close(
    handler: CheckEmbeddingDuplicatesHandler,
) -> None:
    assert handler(_check(_similar("ki-old", 0.99, 0.99, owner=OTHER_TEAM))) == ()


def test_never_flags_the_items_own_versions_when_they_are_close(
    handler: CheckEmbeddingDuplicatesHandler,
) -> None:
    assert handler(_check(_similar("ki-new", 0.99, 0.99))) == ()


def test_never_raises_an_exact_or_near_flag_when_only_similarities_are_given(
    handler: CheckEmbeddingDuplicatesHandler,
) -> None:
    flags = handler(_check(_similar("ki-old", 1.0, 1.0)))

    assert [flag.kind for flag in flags] == [DuplicateKind.OVERLAP]


def test_publishes_duplicate_detected_only_for_new_flags_when_run_twice(
    handler: CheckEmbeddingDuplicatesHandler, publisher: InMemoryEventPublisher
) -> None:
    command = _check(_similar("ki-old", 0.97, 0.97))

    handler(command)
    handler(command)

    assert [type(event) for event in publisher.events] == [DuplicateDetected]


def test_clears_earlier_embedding_flags_when_nothing_is_close_anymore(
    handler: CheckEmbeddingDuplicatesHandler,
    repository: InMemoryEmbeddingDuplicateFlagRepository,
) -> None:
    handler(_check(_similar("ki-old", 0.97, 0.97)))

    handler(_check())

    assert repository.list_embedding_flags("ki-new", V1) == []


def test_orders_flags_by_item_id_when_several_items_are_close(
    handler: CheckEmbeddingDuplicatesHandler,
) -> None:
    flags = handler(_check(_similar("ki-b", 0.97, 0.97), _similar("ki-a", 0.9, 0.9)))

    assert [flag.existing_item_id for flag in flags] == ["ki-a", "ki-b"]


@given(st.lists(st.floats(min_value=0.0, max_value=1.0), min_size=1, max_size=20))
def test_a_flag_score_is_the_share_of_close_chunks_when_any_flag_is_raised(
    scores: list[float],
) -> None:
    handler = CheckEmbeddingDuplicatesHandler(
        flag_repository=InMemoryEmbeddingDuplicateFlagRepository(),
        clock=FakeClock(),
        event_publisher=InMemoryEventPublisher(),
        duplicate_from_similarity=0.95,
        overlap_from_similarity=0.85,
        min_chunk_share=0.5,
    )

    flags = handler(_check(_similar("ki-old", *scores)))

    for flag in flags:
        threshold = 0.85 if flag.is_ambiguous else 0.95
        assert flag.score == sum(score >= threshold for score in scores) / len(scores)
        assert flag.score >= 0.5
