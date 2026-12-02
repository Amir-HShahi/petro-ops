"""The Node hierarchy read from the Organizational Hierarchy context (spec §6.1)."""

from offline_rag.organization.application.hierarchy_queries import HierarchyQueries
from offline_rag.rag.application.errors import NodeNotFoundError
from offline_rag.rag.infrastructure.errors import NodeRegistryUnavailableError
from offline_rag.shared_kernel.confidentiality_level import ConfidentialityLevel
from offline_rag.shared_kernel.errors import InfrastructureError
from offline_rag.shared_kernel.node_identifier import NodeIdentifier


class OrganizationNodeHierarchy:
    """Asks Organizational Hierarchy for the Nodes, their parents and confidentiality limits.

    RAG Core only needs ids, parent links and levels, so it reaches the other
    context through its read-only queries and turns its storage errors into a
    RAG error. The registry is small, so every call reads all Nodes.
    """

    def __init__(self, hierarchy_queries: HierarchyQueries) -> None:
        """Read the Nodes through `hierarchy_queries`."""
        self._hierarchy_queries = hierarchy_queries

    def confidentiality_of(self, node_id: NodeIdentifier) -> ConfidentialityLevel:
        """Return the confidentiality limit of the Node.

        Raises:
            NodeNotFoundError: No Node has this id.
            NodeRegistryUnavailableError: The registered Nodes cannot be read.
        """
        try:
            nodes = self._hierarchy_queries.list_nodes()
        except InfrastructureError as error:
            raise NodeRegistryUnavailableError from error
        for node in nodes:
            if node.node_id == node_id:
                return node.confidentiality
        raise NodeNotFoundError(node_id.value)

    def hierarchy_edges(self) -> list[tuple[NodeIdentifier, NodeIdentifier]]:
        """Return `(parent, child)` for every Node that has a parent.

        Raises:
            NodeRegistryUnavailableError: The registered Nodes cannot be read.
        """
        try:
            nodes = self._hierarchy_queries.list_nodes()
        except InfrastructureError as error:
            raise NodeRegistryUnavailableError from error
        return [
            (node.parent_node_id, node.node_id) for node in nodes if node.parent_node_id is not None
        ]
