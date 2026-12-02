"""Which Nodes' knowledge a question may use (spec §8.1 step 3, §8.4; ADR 0015)."""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass

from offline_rag.shared_kernel.confidentiality_level import ConfidentialityLevel
from offline_rag.shared_kernel.node_identifier import NodeIdentifier

_RANK_BY_LEVEL = {
    ConfidentialityLevel.PUBLIC: 0,
    ConfidentialityLevel.INTERNAL: 1,
    ConfidentialityLevel.CONFIDENTIAL: 2,
}


def confidentiality_rank(level: ConfidentialityLevel) -> int:
    """Return the order of a level: public 0, internal 1, confidential 2.

    The enum values are strings that do not sort in this order, so never compare them.
    """
    return _RANK_BY_LEVEL[level]


def is_visible_at(*, item_level: ConfidentialityLevel, limit: ConfidentialityLevel) -> bool:
    """Return whether an item of `item_level` may be shown under `limit`."""
    return confidentiality_rank(item_level) <= confidentiality_rank(limit)


@dataclass(frozen=True, slots=True)
class RetrievalScope:
    """The owner Nodes and the highest confidentiality a search may return.

    Attributes:
        owner_node_ids: Nodes whose KnowledgeItems may be used.
        max_confidentiality: The highest level an item may have.
    """

    owner_node_ids: frozenset[NodeIdentifier]
    max_confidentiality: ConfidentialityLevel

    def allows(
        self, *, owner_node_id: NodeIdentifier, confidentiality: ConfidentialityLevel
    ) -> bool:
        """Return whether an item of this owner and level is inside the scope."""
        return owner_node_id in self.owner_node_ids and is_visible_at(
            item_level=confidentiality, limit=self.max_confidentiality
        )


class RetrievalScopePolicy:
    """A Node sees its own knowledge and that of every Node below it, never above or beside."""

    def scope_for(
        self,
        *,
        node_id: NodeIdentifier,
        confidentiality: ConfidentialityLevel,
        hierarchy_edges: Iterable[tuple[NodeIdentifier, NodeIdentifier]],
    ) -> RetrievalScope:
        """Return the scope of a requesting Node.

        Args:
            node_id: The Node that asks.
            confidentiality: The confidentiality limit of that Node.
            hierarchy_edges: `(parent, child)` pairs of the whole hierarchy.
        """
        children_of: defaultdict[NodeIdentifier, list[NodeIdentifier]] = defaultdict(list)
        for parent, child in hierarchy_edges:
            children_of[parent].append(child)

        allowed = {node_id}
        pending = [node_id]
        while pending:
            for child in children_of[pending.pop()]:
                if child not in allowed:
                    allowed.add(child)
                    pending.append(child)
        return RetrievalScope(frozenset(allowed), confidentiality)
