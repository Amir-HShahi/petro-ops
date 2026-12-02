from datetime import date

import pytest

from offline_rag.rag.domain.errors import FilterInvalidError, QuestionEmptyError
from offline_rag.rag.domain.metadata_filter import MetadataFilter
from offline_rag.rag.domain.retrieval_query import RetrievalQuery
from offline_rag.rag.domain.retrieval_scope import (
    RetrievalScopePolicy,
    confidentiality_rank,
    is_visible_at,
)
from offline_rag.rag.domain.retrieved_chunk import SimilarityScore
from offline_rag.shared_kernel.confidentiality_level import ConfidentialityLevel
from offline_rag.shared_kernel.node_identifier import NodeIdentifier


def node(value: str) -> NodeIdentifier:
    return NodeIdentifier(value)


def test_query_collapses_whitespace() -> None:
    assert RetrievalQuery("  what \n is\t P-101?  ").text == "what is P-101?"


@pytest.mark.parametrize("blank", ["", "   ", "\n\t"])
def test_blank_query_is_rejected(blank: str) -> None:
    with pytest.raises(QuestionEmptyError):
        RetrievalQuery(blank)


def test_filter_rejects_a_range_that_ends_before_it_starts() -> None:
    with pytest.raises(FilterInvalidError) as error:
        MetadataFilter(from_date=date(2026, 2, 1), to_date=date(2026, 1, 1))
    assert error.value.details["field"] == "from_date"


def test_filter_rejects_blank_metadata_name() -> None:
    with pytest.raises(FilterInvalidError):
        MetadataFilter.of(metadata={" ": "P-101"})


def test_empty_filter_limits_nothing() -> None:
    assert MetadataFilter().is_empty
    assert MetadataFilter().matches(document_type=None, document_date=None, metadata={})


def test_filter_matches_every_limit_that_is_set() -> None:
    limit = MetadataFilter.of(
        document_type="PDF",
        from_date=date(2026, 1, 1),
        to_date=date(2026, 12, 31),
        metadata={"equipment": "P-101"},
    )

    assert limit.matches(
        document_type="PDF", document_date=date(2026, 5, 1), metadata={"equipment": "P-101"}
    )
    assert not limit.matches(
        document_type="DOCX", document_date=date(2026, 5, 1), metadata={"equipment": "P-101"}
    )
    assert not limit.matches(
        document_type="PDF", document_date=date(2025, 5, 1), metadata={"equipment": "P-101"}
    )
    assert not limit.matches(
        document_type="PDF", document_date=None, metadata={"equipment": "P-101"}
    )
    assert not limit.matches(
        document_type="PDF", document_date=date(2026, 5, 1), metadata={"equipment": "P-102"}
    )


def test_confidentiality_is_ordered_by_rank_not_by_string() -> None:
    # As strings, "internal" < "public", which is the wrong way round.
    assert confidentiality_rank(ConfidentialityLevel.PUBLIC) < confidentiality_rank(
        ConfidentialityLevel.INTERNAL
    )
    assert confidentiality_rank(ConfidentialityLevel.INTERNAL) < confidentiality_rank(
        ConfidentialityLevel.CONFIDENTIAL
    )
    assert is_visible_at(
        item_level=ConfidentialityLevel.PUBLIC, limit=ConfidentialityLevel.INTERNAL
    )
    assert not is_visible_at(
        item_level=ConfidentialityLevel.CONFIDENTIAL, limit=ConfidentialityLevel.INTERNAL
    )


def test_scope_is_the_node_and_everything_below_it() -> None:
    edges = [
        (node("root"), node("a")),
        (node("root"), node("b")),
        (node("a"), node("a1")),
        (node("a1"), node("a11")),
    ]

    scope = RetrievalScopePolicy().scope_for(
        node_id=node("a"),
        confidentiality=ConfidentialityLevel.INTERNAL,
        hierarchy_edges=edges,
    )

    assert scope.owner_node_ids == {node("a"), node("a1"), node("a11")}
    assert scope.max_confidentiality is ConfidentialityLevel.INTERNAL


def test_scope_of_a_leaf_is_itself() -> None:
    scope = RetrievalScopePolicy().scope_for(
        node_id=node("b"),
        confidentiality=ConfidentialityLevel.PUBLIC,
        hierarchy_edges=[(node("root"), node("b"))],
    )

    assert scope.owner_node_ids == {node("b")}


def test_scope_allows_checks_owner_and_confidentiality() -> None:
    scope = RetrievalScopePolicy().scope_for(
        node_id=node("a"), confidentiality=ConfidentialityLevel.INTERNAL, hierarchy_edges=[]
    )

    assert scope.allows(owner_node_id=node("a"), confidentiality=ConfidentialityLevel.PUBLIC)
    assert not scope.allows(
        owner_node_id=node("a"), confidentiality=ConfidentialityLevel.CONFIDENTIAL
    )
    assert not scope.allows(owner_node_id=node("b"), confidentiality=ConfidentialityLevel.PUBLIC)


def test_scope_survives_a_cycle_in_the_edges() -> None:
    scope = RetrievalScopePolicy().scope_for(
        node_id=node("a"),
        confidentiality=ConfidentialityLevel.PUBLIC,
        hierarchy_edges=[(node("a"), node("b")), (node("b"), node("a"))],
    )

    assert scope.owner_node_ids == {node("a"), node("b")}


def test_similarity_score_must_be_finite() -> None:
    with pytest.raises(ValueError, match="finite"):
        SimilarityScore(float("nan"))
