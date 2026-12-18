from collections.abc import Sequence
from datetime import UTC, datetime

import psycopg
import pytest
from tests.fakes.knowledge import FakeClock, InMemoryEventPublisher
from tests.integration.knowledge.conftest import migrate
from tests.integration.rag.pgvector_schema import (  # noqa: F401
    add_knowledge_item,
    pgvector_url,
    rag_database,
)

from offline_rag.knowledge.application.check_embedding_duplicates import (
    CheckEmbeddingDuplicatesHandler,
)
from offline_rag.knowledge.domain.duplicate_detection import DuplicateFlag, DuplicateKind
from offline_rag.knowledge.domain.version_tag import VersionTag
from offline_rag.rag.domain.chunk_to_index import ChunkToIndex, Embedding
from offline_rag.rag.infrastructure.knowledge_duplicate_reporter import PgVectorDuplicateReporter
from offline_rag.rag.infrastructure.postgres_database import PostgresDatabase
from offline_rag.rag.infrastructure.postgres_vector_index import PgVectorIndex
from offline_rag.shared_kernel.confidentiality_level import ConfidentialityLevel
from offline_rag.shared_kernel.node_identifier import NodeIdentifier

pytestmark = pytest.mark.integration

DIMENSION = 768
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


def _vector(*leading: float) -> Embedding:
    return (*leading, *([0.0] * (DIMENSION - len(leading))))


def _chunk(
    item_id: str, order: int, *, version: str = "v1", owner: NodeIdentifier = TEAM
) -> ChunkToIndex:
    return ChunkToIndex(
        chunk_id=f"{item_id}-{version}-{order}",
        knowledge_item_id=item_id,
        version_tag=version,
        order=order,
        text="Wall loss in the splash zone.",
        token_count=6,
        owner_node_id=owner,
        confidentiality=ConfidentialityLevel.INTERNAL,
        document_date=datetime(2026, 3, 1, tzinfo=UTC).date(),
    )


@pytest.fixture
def index(rag_database: PostgresDatabase) -> PgVectorIndex:  # noqa: F811
    return PgVectorIndex(rag_database, embedding_model="embeddinggemma:300m")


@pytest.fixture
def flags() -> InMemoryEmbeddingDuplicateFlagRepository:
    return InMemoryEmbeddingDuplicateFlagRepository()


@pytest.fixture
def reporter(
    rag_database: PostgresDatabase,  # noqa: F811
    flags: InMemoryEmbeddingDuplicateFlagRepository,
) -> PgVectorDuplicateReporter:
    handler = CheckEmbeddingDuplicatesHandler(
        flag_repository=flags,
        clock=FakeClock(),
        event_publisher=InMemoryEventPublisher(),
        duplicate_from_similarity=0.95,
        overlap_from_similarity=0.85,
        min_chunk_share=0.5,
    )
    return PgVectorDuplicateReporter(rag_database, handler, overlap_from_similarity=0.85)


def _index(
    index: PgVectorIndex,
    url: str,
    item_id: str,
    vectors: Sequence[Embedding],
    *,
    version: str = "v1",
    active_version: str | None = None,
    owner: NodeIdentifier = TEAM,
) -> None:
    add_knowledge_item(
        url, item_id, owner_node_id=owner.value, active_version_tag=active_version or version
    )
    chunks = [_chunk(item_id, order, version=version, owner=owner) for order in range(len(vectors))]
    index.upsert(chunks, vectors)


def test_flags_an_overlap_when_most_chunks_match_another_item_of_the_node(
    index: PgVectorIndex,
    pgvector_url: str,  # noqa: F811
    reporter: PgVectorDuplicateReporter,
    flags: InMemoryEmbeddingDuplicateFlagRepository,
) -> None:
    _index(index, pgvector_url, "ki-old", [_vector(1.0), _vector(0.0, 1.0)])
    _index(index, pgvector_url, "ki-new", [_vector(1.0, 0.01), _vector(0.0, 0.0, 1.0)])

    reporter.report("ki-new", "v1")

    stored = flags.list_embedding_flags("ki-new", V1)
    assert [(flag.existing_item_id, flag.kind, flag.score) for flag in stored] == [
        ("ki-old", DuplicateKind.OVERLAP, 0.5)
    ]


def test_gives_each_chunk_its_best_similarity_in_order_when_measuring(
    index: PgVectorIndex,
    pgvector_url: str,  # noqa: F811
    reporter: PgVectorDuplicateReporter,
) -> None:
    _index(index, pgvector_url, "ki-old", [_vector(1.0), _vector(0.0, 1.0)])
    _index(index, pgvector_url, "ki-new", [_vector(0.0, 0.0, 1.0), _vector(0.0, 1.0)])

    command = reporter.measure("ki-new", "v1")

    assert command is not None
    assert command.owner_node_id == TEAM
    [similarity] = command.similarities
    assert similarity.existing_item_id == "ki-old"
    assert similarity.chunk_similarities == pytest.approx((0.0, 1.0))


def test_ignores_items_of_other_nodes_and_inactive_versions_when_measuring(
    index: PgVectorIndex,
    pgvector_url: str,  # noqa: F811
    reporter: PgVectorDuplicateReporter,
) -> None:
    _index(index, pgvector_url, "ki-elsewhere", [_vector(1.0)], owner=OTHER_TEAM)
    _index(index, pgvector_url, "ki-old", [_vector(1.0)], version="v1", active_version="v2")
    _index(index, pgvector_url, "ki-new", [_vector(1.0)])

    command = reporter.measure("ki-new", "v1")

    assert command is not None
    assert command.similarities == ()


def test_ignores_chunks_below_the_overlap_threshold_when_measuring(
    index: PgVectorIndex,
    pgvector_url: str,  # noqa: F811
    reporter: PgVectorDuplicateReporter,
) -> None:
    _index(index, pgvector_url, "ki-old", [_vector(1.0, 1.0)])
    _index(index, pgvector_url, "ki-new", [_vector(1.0)])

    command = reporter.measure("ki-new", "v1")

    # cos 45 degrees is about 0.71, under the 0.85 threshold.
    assert command is not None
    assert command.similarities == ()


def test_reports_nothing_when_the_version_has_no_indexed_chunks(
    reporter: PgVectorDuplicateReporter,
    flags: InMemoryEmbeddingDuplicateFlagRepository,
) -> None:
    reporter.report("ki-missing", "v1")

    assert reporter.measure("ki-missing", "v1") is None
    assert flags.flags == {}


def _insert_version(connection: psycopg.Connection[tuple[object, ...]], item_id: str) -> None:
    connection.execute(
        "INSERT INTO knowledge_version (item_id, version_tag, sequence_number,"
        " source_file_name, source_file_reference, document_format, content_hash,"
        " metadata, created_at) VALUES (%s, 'v1', 1, 'f.pdf', 'ref', 'pdf', 'h', '{}', now())",
        (item_id,),
    )


def test_keeps_both_sources_of_a_flag_and_drops_embedding_ones_when_migrated_down(
    pgvector_url: str,  # noqa: F811
) -> None:
    for item_id in ("ki-new", "ki-old"):
        add_knowledge_item(pgvector_url, item_id, owner_node_id=TEAM.value, active_version_tag="v1")
    insert_flag = (
        "INSERT INTO knowledge_duplicate_flag (item_id, version_tag, existing_item_id,"
        " existing_version_tag, kind, score, is_ambiguous, source)"
        " VALUES ('ki-new', 'v1', 'ki-old', 'v1', 'overlap', 0.5, false, %s)"
    )
    with psycopg.connect(pgvector_url, autocommit=True) as connection:
        for item_id in ("ki-new", "ki-old"):
            _insert_version(connection, item_id)
        connection.execute(insert_flag, ("lexical",))
        connection.execute(insert_flag, ("embedding",))
        with pytest.raises(psycopg.errors.CheckViolation):
            connection.execute(insert_flag, ("guess",))

    migrate(pgvector_url, "0011", downgrade=True)
    with psycopg.connect(pgvector_url) as connection:
        rows = connection.execute("SELECT * FROM knowledge_duplicate_flag").fetchall()
    assert len(rows) == 1

    migrate(pgvector_url)
    with psycopg.connect(pgvector_url) as connection:
        sources = connection.execute("SELECT source FROM knowledge_duplicate_flag").fetchall()
    assert sources == [("lexical",)]
