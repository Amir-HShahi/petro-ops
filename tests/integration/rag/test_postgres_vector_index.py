from dataclasses import replace
from datetime import date

import psycopg
import pytest
from tests.integration.knowledge.conftest import migrate
from tests.integration.rag.pgvector_schema import (  # noqa: F401
    add_knowledge_item,
    pgvector_url,
    rag_database,
    vector_extension_schema,
)

from offline_rag.rag.domain.chunk_to_index import ChunkToIndex, Embedding
from offline_rag.rag.domain.metadata_filter import MetadataFilter
from offline_rag.rag.domain.retrieval_query import RetrievalQuery
from offline_rag.rag.domain.retrieval_scope import RetrievalScope
from offline_rag.rag.infrastructure.errors import VectorIndexUnavailableError
from offline_rag.rag.infrastructure.postgres_database import PostgresDatabase
from offline_rag.rag.infrastructure.postgres_vector_index import PgVectorIndex
from offline_rag.shared_kernel.confidentiality_level import ConfidentialityLevel
from offline_rag.shared_kernel.node_identifier import NodeIdentifier

pytestmark = pytest.mark.integration

DIMENSION = 768
TEAM = NodeIdentifier("sp12_inspection_team")
PLATFORM = NodeIdentifier("platform_sp12")
OTHER_TEAM = NodeIdentifier("sp13_inspection_team")
EVERYTHING = MetadataFilter()


def _vector(*leading: float) -> Embedding:
    return (*leading, *([0.0] * (DIMENSION - len(leading))))


def _chunk(
    chunk_id: str,
    *,
    item_id: str = "ki-1",
    version: str = "v1",
    text: str = "Wall loss in the splash zone of the riser.",
    owner: NodeIdentifier = TEAM,
    confidentiality: ConfidentialityLevel = ConfidentialityLevel.INTERNAL,
    document_type: str | None = "PDF",
    document_date: date | None = date(2026, 3, 1),
    metadata: tuple[tuple[str, str], ...] = (("equipment", "P-101"),),
) -> ChunkToIndex:
    return ChunkToIndex(
        chunk_id=chunk_id,
        knowledge_item_id=item_id,
        version_tag=version,
        order=0,
        text=text,
        token_count=len(text.split()),
        heading_path=("Inspection", "Riser"),
        page_or_section="p. 4",
        owner_node_id=owner,
        confidentiality=confidentiality,
        document_type=document_type,
        document_date=document_date,
        metadata=metadata,
    )


@pytest.fixture
def index(rag_database: PostgresDatabase) -> PgVectorIndex:  # noqa: F811
    return PgVectorIndex(rag_database, embedding_model="embeddinggemma:300m")


def _scope(
    *owners: NodeIdentifier, limit: ConfidentialityLevel = ConfidentialityLevel.CONFIDENTIAL
) -> RetrievalScope:
    return RetrievalScope(frozenset(owners or {TEAM}), limit)


def _store(
    index: PgVectorIndex, url: str, *chunks: ChunkToIndex, active: dict[str, str] | None = None
) -> None:
    for chunk in chunks:
        version = (active or {}).get(chunk.knowledge_item_id, chunk.version_tag)
        add_knowledge_item(
            url,
            chunk.knowledge_item_id,
            owner_node_id=chunk.owner_node_id.value,
            active_version_tag=version,
        )
    index.upsert(chunks, [_vector(1.0, float(n)) for n in range(len(chunks))])


def _ids_by_vector(
    index: PgVectorIndex,
    *,
    scope: RetrievalScope | None = None,
    filters: MetadataFilter = EVERYTHING,
) -> list[str]:
    found = index.search_by_vector(_vector(1.0), scope=scope or _scope(), filters=filters, limit=10)
    return sorted(chunk.chunk_id for chunk in found)


def _ids_by_keyword(
    index: PgVectorIndex,
    question: str = "splash zone wall loss",
    *,
    scope: RetrievalScope | None = None,
    filters: MetadataFilter = EVERYTHING,
) -> list[str]:
    found = index.search_by_keyword(
        RetrievalQuery(question), scope=scope or _scope(), filters=filters, limit=10
    )
    return sorted(chunk.chunk_id for chunk in found)


def test_returns_the_nearest_chunk_first_when_searching_by_vector(
    index: PgVectorIndex,
    pgvector_url: str,  # noqa: F811
) -> None:
    near, far = _chunk("near", item_id="ki-1"), _chunk("far", item_id="ki-2")
    add_knowledge_item(pgvector_url, "ki-1", owner_node_id=TEAM.value, active_version_tag="v1")
    add_knowledge_item(pgvector_url, "ki-2", owner_node_id=TEAM.value, active_version_tag="v1")
    index.upsert([near, far], [_vector(1.0, 0.1), _vector(0.1, 1.0)])

    found = index.search_by_vector(_vector(1.0), scope=_scope(), filters=EVERYTHING, limit=2)

    assert [chunk.chunk_id for chunk in found] == ["near", "far"]
    assert found[0].score.value > found[1].score.value
    assert found[0].page_or_section == "p. 4"


def test_ranks_fuller_word_matches_first_when_searching_by_keyword(
    index: PgVectorIndex,
    pgvector_url: str,  # noqa: F811
) -> None:
    _store(
        index,
        pgvector_url,
        _chunk("full", item_id="ki-1", text="Wall loss in the splash zone."),
        _chunk("partial", item_id="ki-2", text="The splash guard was painted."),
        _chunk("none", item_id="ki-3", text="Pump seal replaced."),
    )

    found = index.search_by_keyword(
        RetrievalQuery("splash zone wall loss"), scope=_scope(), filters=EVERYTHING, limit=10
    )

    assert [chunk.chunk_id for chunk in found] == ["full", "partial"]


def test_finds_nothing_by_keyword_when_the_question_has_only_stop_words(
    index: PgVectorIndex,
    pgvector_url: str,  # noqa: F811
) -> None:
    _store(index, pgvector_url, _chunk("c1"))

    assert _ids_by_keyword(index, "what is the") == []


def test_hides_owners_outside_the_scope_when_searching(
    index: PgVectorIndex,
    pgvector_url: str,  # noqa: F811
) -> None:
    _store(
        index,
        pgvector_url,
        _chunk("mine", item_id="ki-1"),
        _chunk("parent", item_id="ki-2", owner=PLATFORM),
        _chunk("sibling", item_id="ki-3", owner=OTHER_TEAM),
    )

    assert _ids_by_vector(index) == ["mine"]
    assert _ids_by_keyword(index) == ["mine"]
    assert _ids_by_vector(index, scope=_scope(TEAM, PLATFORM)) == ["mine", "parent"]


def test_hides_items_above_the_node_confidentiality_when_searching(
    index: PgVectorIndex,
    pgvector_url: str,  # noqa: F811
) -> None:
    _store(
        index,
        pgvector_url,
        _chunk("public", item_id="ki-1", confidentiality=ConfidentialityLevel.PUBLIC),
        _chunk("internal", item_id="ki-2", confidentiality=ConfidentialityLevel.INTERNAL),
        _chunk("secret", item_id="ki-3", confidentiality=ConfidentialityLevel.CONFIDENTIAL),
    )
    internal_scope = _scope(TEAM, limit=ConfidentialityLevel.INTERNAL)

    assert _ids_by_vector(index, scope=internal_scope) == ["internal", "public"]
    assert _ids_by_keyword(index, scope=internal_scope) == ["internal", "public"]


def test_returns_only_the_active_version_when_an_old_version_is_still_indexed(
    index: PgVectorIndex,
    pgvector_url: str,  # noqa: F811
) -> None:
    _store(
        index,
        pgvector_url,
        _chunk("old", version="v1"),
        _chunk("new", version="v2"),
        active={"ki-1": "v2"},
    )

    assert _ids_by_vector(index) == ["new"]
    assert _ids_by_keyword(index) == ["new"]


def test_returns_nothing_of_an_item_when_knowledge_management_does_not_know_it(
    index: PgVectorIndex,
) -> None:
    index.upsert([_chunk("orphan")], [_vector(1.0)])

    assert _ids_by_vector(index) == []


def test_keeps_only_the_document_type_when_filtering_by_it(
    index: PgVectorIndex,
    pgvector_url: str,  # noqa: F811
) -> None:
    _store(
        index,
        pgvector_url,
        _chunk("pdf", item_id="ki-1", document_type="PDF"),
        _chunk("docx", item_id="ki-2", document_type="DOCX"),
        _chunk("unknown", item_id="ki-3", document_type=None),
    )
    only_pdf = MetadataFilter(document_type="PDF")

    assert _ids_by_vector(index, filters=only_pdf) == ["pdf"]
    assert _ids_by_keyword(index, filters=only_pdf) == ["pdf"]


def test_keeps_dates_inside_the_range_inclusive_when_filtering_by_dates(
    index: PgVectorIndex,
    pgvector_url: str,  # noqa: F811
) -> None:
    _store(
        index,
        pgvector_url,
        _chunk("before", item_id="ki-1", document_date=date(2025, 12, 31)),
        _chunk("first_day", item_id="ki-2", document_date=date(2026, 1, 1)),
        _chunk("last_day", item_id="ki-3", document_date=date(2026, 6, 30)),
        _chunk("after", item_id="ki-4", document_date=date(2026, 7, 1)),
    )
    first_half = MetadataFilter(from_date=date(2026, 1, 1), to_date=date(2026, 6, 30))

    assert _ids_by_vector(index, filters=first_half) == ["first_day", "last_day"]
    assert _ids_by_keyword(index, filters=MetadataFilter(from_date=date(2026, 7, 1))) == ["after"]
    assert _ids_by_vector(index, filters=MetadataFilter(to_date=date(2025, 12, 31))) == ["before"]


def test_keeps_items_with_every_metadata_value_when_filtering_by_metadata(
    index: PgVectorIndex,
    pgvector_url: str,  # noqa: F811
) -> None:
    _store(
        index,
        pgvector_url,
        _chunk("both", item_id="ki-1", metadata=(("equipment", "P-101"), ("site", "SP12"))),
        _chunk("one", item_id="ki-2", metadata=(("equipment", "P-101"),)),
        _chunk("other", item_id="ki-3", metadata=(("equipment", "P-202"),)),
    )

    by_equipment = MetadataFilter.of(metadata={"equipment": "P-101"})
    by_both = MetadataFilter.of(metadata={"equipment": "P-101", "site": "SP12"})

    assert _ids_by_vector(index, filters=by_equipment) == ["both", "one"]
    assert _ids_by_keyword(index, filters=by_both) == ["both"]


def test_replaces_a_chunk_when_it_is_upserted_again(
    index: PgVectorIndex,
    pgvector_url: str,  # noqa: F811
) -> None:
    chunk = _chunk("c1")
    _store(index, pgvector_url, chunk)

    index.upsert([replace(chunk, text="Pump seal replaced.")], [_vector(1.0)])

    assert index.indexed_chunk_count("ki-1", "v1") == 1
    assert _ids_by_keyword(index, "pump seal") == ["c1"]
    assert _ids_by_keyword(index, "splash zone") == []


def test_removes_only_that_version_when_deleting_and_is_safe_to_repeat(
    index: PgVectorIndex,
    pgvector_url: str,  # noqa: F811
) -> None:
    _store(index, pgvector_url, _chunk("old", version="v1"), _chunk("new", version="v2"))

    index.delete_item_version("ki-1", "v1")
    index.delete_item_version("ki-1", "v1")

    assert index.indexed_chunk_count("ki-1", "v1") == 0
    assert index.indexed_chunk_count("ki-1", "v2") == 1


def test_counts_only_active_versions_when_totalling_the_index(
    index: PgVectorIndex,
    pgvector_url: str,  # noqa: F811
) -> None:
    _store(
        index,
        pgvector_url,
        _chunk("old", version="v1"),
        _chunk("new_a", version="v2"),
        _chunk("new_b", version="v2"),
        _chunk("other", item_id="ki-2"),
        active={"ki-1": "v2"},
    )

    assert index.indexed_chunk_total() == 3
    assert index.indexed_chunk_count("ki-1", "v1") == 1


def test_raises_index_unavailable_when_the_embedding_has_the_wrong_size(
    index: PgVectorIndex,
) -> None:
    with pytest.raises(VectorIndexUnavailableError):
        index.upsert([_chunk("c1")], [(1.0, 0.0)])


def test_raises_index_unavailable_when_postgres_cannot_be_reached() -> None:
    with PostgresDatabase(
        "postgresql://nobody@127.0.0.1:9/none", pool_size=1, connect_timeout_s=1
    ) as unreachable:
        index = PgVectorIndex(unreachable, embedding_model="embeddinggemma:300m")

        with pytest.raises(VectorIndexUnavailableError):
            index.indexed_chunk_total()


def test_drops_the_index_and_comes_back_when_migrated_down_and_up(
    pgvector_url: str,  # noqa: F811
) -> None:
    if vector_extension_schema(pgvector_url) != _current_schema(pgvector_url):
        pytest.skip("pgvector is installed outside the test schema; dropping it is not safe.")

    migrate(pgvector_url, "0010", downgrade=True)
    assert _table_exists(pgvector_url, "rag_chunk_index") is False
    assert vector_extension_schema(pgvector_url) is None

    migrate(pgvector_url)
    assert _table_exists(pgvector_url, "rag_chunk_index") is True


def _current_schema(url: str) -> str:
    with psycopg.connect(url) as connection:
        row = connection.execute("SELECT current_schema()").fetchone()
    assert row is not None
    return str(row[0])


def _table_exists(url: str, table: str) -> bool:
    with psycopg.connect(url) as connection:
        row = connection.execute("SELECT to_regclass(%s) IS NOT NULL", (table,)).fetchone()
    assert row is not None
    return bool(row[0])
