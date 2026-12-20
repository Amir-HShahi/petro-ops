"""DuplicateFlags of the embedding check in the local Postgres database (ADR 0010, ADR 0014)."""

from collections.abc import Sequence

from offline_rag.knowledge.domain.duplicate_detection import DuplicateFlag
from offline_rag.knowledge.domain.version_tag import VersionTag
from offline_rag.knowledge.infrastructure.postgres_database import PostgresDatabase
from offline_rag.knowledge.infrastructure.postgres_duplicate_flag_repository import (
    flag_from_row,
)

_INSERT_FLAG = """
INSERT INTO knowledge_duplicate_flag
    (item_id, version_tag, existing_item_id, existing_version_tag, kind, score, is_ambiguous,
     source)
VALUES (%s, %s, %s, %s, %s, %s, %s, 'embedding')
"""


class PostgresEmbeddingDuplicateFlagRepository:
    """Stores the flags found from embeddings, apart from the lexical ones of the same table."""

    def __init__(self, database: PostgresDatabase) -> None:
        self._database = database

    def replace_embedding_flags(
        self, item_id: str, version_tag: VersionTag, flags: Sequence[DuplicateFlag]
    ) -> None:
        """Replace the embedding flags of a version in one transaction.

        Raises:
            KnowledgeStorageError: The database cannot be written.
        """
        with self._database.transaction("replace_embedding_duplicate_flags") as connection:
            connection.execute(
                "DELETE FROM knowledge_duplicate_flag"
                " WHERE item_id = %s AND version_tag = %s AND source = 'embedding'",
                (item_id, version_tag.value),
            )
            with connection.cursor() as cursor:
                cursor.executemany(
                    _INSERT_FLAG,
                    [
                        (
                            flag.item_id,
                            flag.version_tag.value,
                            flag.existing_item_id,
                            flag.existing_version_tag.value,
                            flag.kind.value,
                            flag.score,
                            flag.is_ambiguous,
                        )
                        for flag in flags
                    ],
                )

    def list_embedding_flags(self, item_id: str, version_tag: VersionTag) -> list[DuplicateFlag]:
        """Return the embedding flags of a version, ordered by the item each one names.

        Raises:
            KnowledgeStorageError: The database cannot be read.
        """
        with self._database.transaction("list_embedding_duplicate_flags") as connection:
            rows = connection.execute(
                "SELECT * FROM knowledge_duplicate_flag"
                " WHERE item_id = %s AND version_tag = %s AND source = 'embedding'"
                " ORDER BY existing_item_id",
                (item_id, version_tag.value),
            ).fetchall()
        return [flag_from_row(row) for row in rows]
