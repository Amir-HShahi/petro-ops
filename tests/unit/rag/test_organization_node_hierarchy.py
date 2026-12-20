import pytest
from tests.fakes.organization import (
    InMemoryLayerRepository,
    InMemoryNodeRepository,
    registry_layers,
)

from offline_rag.organization.application.hierarchy_queries import HierarchyQueries
from offline_rag.organization.domain.node import Node
from offline_rag.organization.infrastructure.errors import OrganizationStorageError
from offline_rag.rag.application.errors import NodeNotFoundError
from offline_rag.rag.infrastructure.errors import NodeRegistryUnavailableError
from offline_rag.rag.infrastructure.organization_node_hierarchy import OrganizationNodeHierarchy
from offline_rag.shared_kernel.confidentiality_level import ConfidentialityLevel
from offline_rag.shared_kernel.layer_index import LayerIndex
from offline_rag.shared_kernel.node_identifier import NodeIdentifier

COMPANY = NodeIdentifier("national_oil_company")
PLATFORM = NodeIdentifier("platform_sp12")
TEAM = NodeIdentifier("sp12_inspection_team")


def _node(
    node_id: NodeIdentifier,
    layer: int,
    parent: NodeIdentifier | None,
    confidentiality: ConfidentialityLevel,
) -> Node:
    return Node(
        node_id=node_id,
        name=node_id.value,
        layer_index=LayerIndex(layer),
        parent_node_id=parent,
        activity_area="operations",
        reporting_rule="weekly",
        confidentiality=confidentiality,
        is_internal_structure_tracked=True,
    )


NODES = [
    _node(COMPANY, 0, None, ConfidentialityLevel.CONFIDENTIAL),
    _node(PLATFORM, 2, COMPANY, ConfidentialityLevel.INTERNAL),
    _node(TEAM, 4, PLATFORM, ConfidentialityLevel.PUBLIC),
]


class _UnreachableNodeRepository(InMemoryNodeRepository):
    def find_all(self) -> list[Node]:
        operation = "find_all"
        raise OrganizationStorageError(operation)


def _hierarchy(node_repository: InMemoryNodeRepository) -> OrganizationNodeHierarchy:
    return OrganizationNodeHierarchy(
        HierarchyQueries(
            layer_repository=InMemoryLayerRepository(registry_layers()),
            node_repository=node_repository,
        )
    )


@pytest.fixture
def hierarchy() -> OrganizationNodeHierarchy:
    return _hierarchy(InMemoryNodeRepository(NODES))


@pytest.mark.parametrize(
    ("node_id", "expected"),
    [
        (COMPANY, ConfidentialityLevel.CONFIDENTIAL),
        (PLATFORM, ConfidentialityLevel.INTERNAL),
        (TEAM, ConfidentialityLevel.PUBLIC),
    ],
)
def test_confidentiality_is_the_nodes_own_when_the_node_is_registered(
    hierarchy: OrganizationNodeHierarchy, node_id: NodeIdentifier, expected: ConfidentialityLevel
):
    assert hierarchy.confidentiality_of(node_id) == expected


def test_confidentiality_lookup_raises_not_found_when_the_node_is_not_registered(
    hierarchy: OrganizationNodeHierarchy,
):
    with pytest.raises(NodeNotFoundError) as caught:
        hierarchy.confidentiality_of(NodeIdentifier("platform_sp99"))

    assert caught.value.code == "RAG_NODE_NOT_FOUND"


def test_edges_link_each_parent_to_its_child_when_nodes_have_parents(
    hierarchy: OrganizationNodeHierarchy,
):
    assert sorted(hierarchy.hierarchy_edges(), key=lambda edge: edge[1].value) == [
        (COMPANY, PLATFORM),
        (PLATFORM, TEAM),
    ]


def test_edges_are_empty_when_no_node_is_registered():
    assert _hierarchy(InMemoryNodeRepository()).hierarchy_edges() == []


@pytest.mark.parametrize(
    "read",
    [
        lambda hierarchy: hierarchy.confidentiality_of(TEAM),
        lambda hierarchy: hierarchy.hierarchy_edges(),
    ],
    ids=["confidentiality_of", "hierarchy_edges"],
)
def test_reads_fail_with_a_rag_error_when_organization_storage_is_down(read):
    hierarchy = _hierarchy(_UnreachableNodeRepository())

    with pytest.raises(NodeRegistryUnavailableError) as caught:
        read(hierarchy)

    assert caught.value.code == "RAG_NODE_REGISTRY_UNAVAILABLE"
    assert isinstance(caught.value.__cause__, OrganizationStorageError)
