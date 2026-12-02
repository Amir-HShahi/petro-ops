"""Errors raised by the RAG Core use cases."""

from offline_rag.shared_kernel.errors import NotFoundError


class NodeNotFoundError(NotFoundError):
    """A question was asked for a Node that is not registered in Organizational Hierarchy."""

    code = "RAG_NODE_NOT_FOUND"

    def __init__(self, node_id: str) -> None:
        """Create the error for the unknown Node."""
        super().__init__(
            f"Node '{node_id}' is not registered. Check the id, or register the Node first.",
            details={"node_id": node_id},
        )
