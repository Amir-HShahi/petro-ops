import pytest
from hypothesis import given
from hypothesis import strategies as st

from offline_rag.rag.domain.context_assembly import ContextAssembler
from offline_rag.rag.domain.grounded_answer import Citation, GroundedAnswer
from offline_rag.rag.domain.ranking import fuse_rankings
from offline_rag.rag.domain.retrieval_scope import RetrievalScopePolicy
from offline_rag.rag.domain.retrieved_chunk import RetrievedChunk, SimilarityScore
from offline_rag.shared_kernel.confidentiality_level import ConfidentialityLevel
from offline_rag.shared_kernel.node_identifier import NodeIdentifier


def chunk(
    chunk_id: str,
    *,
    item: str = "item-1",
    version: str = "v1",
    order: int = 0,
    text: str | None = None,
    tokens: int = 10,
    score: float = 1.0,
    page: str = "p. 1",
) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=chunk_id,
        knowledge_item_id=item,
        version_tag=version,
        order=order,
        page_or_section=page,
        text=text if text is not None else f"text of {chunk_id}",
        token_count=tokens,
        score=SimilarityScore(score),
    )


def ids(chunks: list[RetrievedChunk]) -> list[str]:
    return [found.chunk_id for found in chunks]


def test_fusion_rewards_a_chunk_found_by_both_searches() -> None:
    vector = [chunk("a"), chunk("b"), chunk("c")]
    keyword = [chunk("c"), chunk("d")]

    fused = fuse_rankings([vector, keyword], k=60)

    assert ids(fused) == ["c", "a", "b", "d"]
    assert fused[0].score.value == pytest.approx(1 / 63 + 1 / 61)


def test_fusion_breaks_ties_by_item_version_order_and_id() -> None:
    fused = fuse_rankings(
        [
            [chunk("x", item="b", order=0)],
            [chunk("y", item="a", order=1)],
            [chunk("z", item="a", order=0)],
        ]
    )

    assert ids(fused) == ["z", "y", "x"]


def test_fusion_of_nothing_is_empty() -> None:
    assert fuse_rankings([[], []]) == []


def test_fusion_rejects_a_k_that_is_not_positive() -> None:
    with pytest.raises(ValueError, match="positive"):
        fuse_rankings([[chunk("a")]], k=0)


chunk_ids = st.lists(st.sampled_from("abcdefgh"), unique=True, max_size=8)


@given(first=chunk_ids, second=chunk_ids, third=chunk_ids, k=st.integers(1, 100))
def test_fusion_does_not_depend_on_the_order_of_the_rankings(
    first: list[str], second: list[str], third: list[str], k: int
) -> None:
    rankings = [[chunk(chunk_id) for chunk_id in ranking] for ranking in (first, second, third)]

    forward = fuse_rankings(rankings, k=k)
    backward = fuse_rankings(list(reversed(rankings)), k=k)

    assert forward == backward


def test_assembler_drops_identical_text_and_keeps_the_better_chunk() -> None:
    context = ContextAssembler(max_tokens=100).assemble(
        [
            chunk("low", text="Same  text", score=0.1),
            chunk("high", text="same text", score=0.9),
        ]
    )

    assert [passage.chunk.chunk_id for passage in context.passages] == ["high"]


def test_assembler_groups_by_item_then_orders_chunks_within_it() -> None:
    context = ContextAssembler(max_tokens=100).assemble(
        [
            chunk("a2", item="a", order=2, score=0.5),
            chunk("b1", item="b", order=1, score=0.9),
            chunk("a1", item="a", order=1, score=0.4),
        ]
    )

    assert [passage.chunk.chunk_id for passage in context.passages] == ["b1", "a1", "a2"]
    assert [passage.number for passage in context.passages] == [1, 2, 3]


def test_assembler_never_cuts_a_chunk_and_still_fits_smaller_ones() -> None:
    context = ContextAssembler(max_tokens=25).assemble(
        [
            chunk("first", tokens=20, score=0.9),
            chunk("big", tokens=20, score=0.8),
            chunk("small", tokens=5, score=0.7),
        ]
    )

    assert [passage.chunk.chunk_id for passage in context.passages] == ["first", "small"]
    assert context.token_count == 25


def test_assembler_with_no_chunks_gives_an_empty_context() -> None:
    assert ContextAssembler(max_tokens=10).assemble([]).is_empty


def test_assembler_rejects_a_negative_budget() -> None:
    with pytest.raises(ValueError, match="negative"):
        ContextAssembler(max_tokens=-1)


def test_passage_label_matches_prompt_v2() -> None:
    context = ContextAssembler(max_tokens=100).assemble(
        [chunk("a", item="ki-7", version="v2", page="p. 4", text="Seal replaced.")]
    )

    assert context.render() == (
        "[1] knowledge_item_id=ki-7 version=v2 page_or_section=p. 4\nSeal replaced."
    )


@given(
    sizes=st.lists(st.integers(0, 50), max_size=15),
    budget=st.integers(0, 120),
)
def test_assembler_never_goes_over_budget(sizes: list[int], budget: int) -> None:
    chunks = [
        chunk(f"c{number}", order=number, tokens=size, score=1 / (number + 1))
        for number, size in enumerate(sizes)
    ]

    context = ContextAssembler(max_tokens=budget).assemble(chunks)

    assert context.token_count <= budget


def test_citations_outside_the_context_are_dropped_and_returned() -> None:
    context = ContextAssembler(max_tokens=100).assemble([chunk("a", item="ki-1", version="v2")])
    real = Citation(knowledge_item_id="ki-1", version="v2", page_or_section="p. 9", quote="q")
    wrong_version = Citation(knowledge_item_id="ki-1", version="v1", page_or_section="", quote="q")
    invented = Citation(knowledge_item_id="ki-9", version="v2", page_or_section="", quote="q")
    answer = GroundedAnswer(
        answer="x",
        is_knowledge_sufficient=True,
        missing_information="",
        citations=(real, wrong_version, invented),
    )

    kept, dropped = answer.without_citations_outside(context)

    assert kept.citations == (real,)
    assert dropped == (wrong_version, invented)


def test_insufficient_answer_has_no_citations_and_says_what_is_missing() -> None:
    answer = GroundedAnswer.insufficient()

    assert not answer.is_knowledge_sufficient
    assert answer.missing_information
    assert answer.citations == ()


@given(parents=st.lists(st.integers(0, 6), min_size=6, max_size=6), asking=st.integers(0, 6))
def test_scope_never_holds_an_ancestor_or_a_sibling(parents: list[int], asking: int) -> None:
    # Node i+1 hangs under a node with a lower index, so the tree has no cycle.
    nodes = [NodeIdentifier(f"n{index}") for index in range(7)]
    parent_of = {index + 1: parents[index] % (index + 1) for index in range(6)}
    edges = [(nodes[parent], nodes[child]) for child, parent in parent_of.items()]

    scope = RetrievalScopePolicy().scope_for(
        node_id=nodes[asking], confidentiality=ConfidentialityLevel.PUBLIC, hierarchy_edges=edges
    )

    def ancestors(index: int) -> set[int]:
        found: set[int] = set()
        while index in parent_of:
            index = parent_of[index]
            found.add(index)
        return found

    allowed = {int(owner.value[1:]) for owner in scope.owner_node_ids}
    assert asking in allowed
    for index in allowed - {asking}:
        assert asking in ancestors(index)
