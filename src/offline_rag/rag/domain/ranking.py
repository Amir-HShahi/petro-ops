"""Reciprocal Rank Fusion of several ranked chunk lists."""

import math
from collections.abc import Sequence
from dataclasses import replace

from offline_rag.rag.domain.retrieved_chunk import RetrievedChunk, SimilarityScore

DEFAULT_RRF_K = 60


def chunk_sort_key(chunk: RetrievedChunk) -> tuple[float, str, str, int, str]:
    """Return the key that orders chunks best first, with ties broken the same way every time."""
    return (
        -chunk.score.value,
        chunk.knowledge_item_id,
        chunk.version_tag,
        chunk.order,
        chunk.chunk_id,
    )


def fuse_rankings(
    rankings: Sequence[Sequence[RetrievedChunk]], *, k: int = DEFAULT_RRF_K
) -> list[RetrievedChunk]:
    """Merge ranked lists into one list, best first, with the fused score as each score.

    A chunk scores the sum of `1 / (k + rank)` over the lists it is in, with rank
    starting at 1. The order of the lists does not change the result.

    Args:
        rankings: Lists of chunks, each best first.
        k: The RRF constant. A larger value flattens the gap between ranks.

    Raises:
        ValueError: `k` is not positive.
    """
    if k <= 0:
        msg = f"k must be positive, got {k}."
        raise ValueError(msg)

    shares: dict[str, list[float]] = {}
    seen: dict[str, RetrievedChunk] = {}
    for ranking in rankings:
        counted: set[str] = set()
        for position, chunk in enumerate(ranking, start=1):
            if chunk.chunk_id in counted:
                continue
            counted.add(chunk.chunk_id)
            shares.setdefault(chunk.chunk_id, []).append(1.0 / (k + position))
            known = seen.get(chunk.chunk_id)
            if known is None or chunk_sort_key(chunk) < chunk_sort_key(known):
                seen[chunk.chunk_id] = chunk

    # `fsum` is exact, so the sum does not depend on the order of the lists.
    fused = [
        replace(chunk, score=SimilarityScore(math.fsum(shares[chunk_id])))
        for chunk_id, chunk in seen.items()
    ]
    return sorted(fused, key=chunk_sort_key)
