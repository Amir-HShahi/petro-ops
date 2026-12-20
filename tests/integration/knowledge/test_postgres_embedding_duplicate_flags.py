import pytest
from tests.integration.knowledge.test_postgres_chunks_and_duplicate_flags import _item

from offline_rag.knowledge.domain.duplicate_detection import DuplicateFlag, DuplicateKind
from offline_rag.knowledge.domain.version_tag import VersionTag
from offline_rag.knowledge.infrastructure.postgres_database import PostgresDatabase
from offline_rag.knowledge.infrastructure.postgres_duplicate_flag_repository import (
    PostgresDuplicateFlagRepository,
)
from offline_rag.knowledge.infrastructure.postgres_embedding_duplicate_flag_repository import (
    PostgresEmbeddingDuplicateFlagRepository,
)
from offline_rag.knowledge.infrastructure.postgres_knowledge_item_repository import (
    PostgresKnowledgeItemRepository,
)

pytestmark = pytest.mark.integration

V1 = VersionTag("v1")


def _flag(existing_item_id: str, score: float) -> DuplicateFlag:
    return DuplicateFlag(
        item_id="ki-a",
        version_tag=V1,
        kind=DuplicateKind.OVERLAP,
        existing_item_id=existing_item_id,
        existing_version_tag=V1,
        score=score,
        is_ambiguous=False,
    )


@pytest.fixture
def repositories(
    database: PostgresDatabase,
) -> tuple[PostgresDuplicateFlagRepository, PostgresEmbeddingDuplicateFlagRepository]:
    items = PostgresKnowledgeItemRepository(database)
    for item_id in ("ki-a", "ki-b", "ki-c"):
        items.add(_item(item_id))
    return PostgresDuplicateFlagRepository(database), PostgresEmbeddingDuplicateFlagRepository(
        database
    )


def test_both_sources_keep_a_flag_on_the_same_pair_when_each_is_stored(
    repositories: tuple[PostgresDuplicateFlagRepository, PostgresEmbeddingDuplicateFlagRepository],
) -> None:
    lexical, embedding = repositories

    lexical.replace("ki-a", V1, [_flag("ki-b", 0.9)])
    embedding.replace_embedding_flags("ki-a", V1, [_flag("ki-b", 0.8)])

    assert [flag.score for flag in lexical.list_by_version("ki-a", V1)] == [0.9]
    assert [flag.score for flag in embedding.list_embedding_flags("ki-a", V1)] == [0.8]


def test_replacing_one_source_leaves_the_other_untouched(
    repositories: tuple[PostgresDuplicateFlagRepository, PostgresEmbeddingDuplicateFlagRepository],
) -> None:
    lexical, embedding = repositories
    lexical.replace("ki-a", V1, [_flag("ki-b", 0.9)])
    embedding.replace_embedding_flags("ki-a", V1, [_flag("ki-b", 0.8)])

    embedding.replace_embedding_flags("ki-a", V1, [_flag("ki-c", 0.7)])
    lexical.replace("ki-a", V1, [])

    assert [flag.existing_item_id for flag in embedding.list_embedding_flags("ki-a", V1)] == [
        "ki-c"
    ]
    assert lexical.list_by_version("ki-a", V1) == []
