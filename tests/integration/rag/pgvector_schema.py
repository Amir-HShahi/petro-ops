"""A migrated schema of its own for each RAG integration test, on a Postgres with pgvector."""

import uuid
from collections.abc import Iterator
from urllib.parse import quote

import psycopg
import pytest
from tests.integration.knowledge.conftest import migrate

from offline_rag.rag.infrastructure.postgres_database import PostgresDatabase
from offline_rag.settings import Settings


def vector_extension_schema(url: str) -> str | None:
    """Return the schema the `vector` extension is installed in, or None."""
    with psycopg.connect(url) as connection:
        row = connection.execute(
            "SELECT extnamespace::regnamespace::text FROM pg_extension WHERE extname = 'vector'"
        ).fetchone()
    return None if row is None else str(row[0])


@pytest.fixture
def pgvector_url() -> Iterator[str]:
    """Yield a URL to an empty, migrated schema, dropped after the test.

    Skips when Postgres is not reachable or has no pgvector to install.
    """
    base_url = Settings().database_url
    schema = f"test_{uuid.uuid4().hex[:12]}"
    try:
        with psycopg.connect(base_url, connect_timeout=2, autocommit=True) as connection:
            has_vector = connection.execute(
                "SELECT 1 FROM pg_available_extensions WHERE name = 'vector'"
            ).fetchone()
            if has_vector is None:
                pytest.skip("Postgres at DATABASE_URL has no pgvector extension (ADR 0014).")
            connection.execute(f'CREATE SCHEMA "{schema}"')
            # `public` stays on the path below, so the `vector` type is found when the
            # extension lives there. An empty version table of the test schema hides
            # the one in `public`; otherwise Alembic would see `public` at head and
            # create nothing, and the tests would write into the real tables.
            connection.execute(
                f'CREATE TABLE "{schema}".alembic_version (version_num varchar(32) NOT NULL,'
                " CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num))"
            )
    except psycopg.OperationalError as error:
        pytest.skip(f"Postgres at DATABASE_URL is not reachable: {error}")

    separator = "&" if "?" in base_url else "?"
    url = f"{base_url}{separator}options={quote(f'-csearch_path={schema},public')}"
    migrate(url)
    _require_tables_in(url, schema)
    yield url
    with psycopg.connect(base_url, autocommit=True) as connection:
        connection.execute(f'DROP SCHEMA "{schema}" CASCADE')


def _require_tables_in(url: str, schema: str) -> None:
    with psycopg.connect(url) as connection:
        for table in ("knowledge_item", "rag_chunk_index", "knowledge_duplicate_flag"):
            row = connection.execute(
                "SELECT relnamespace::regnamespace::text FROM pg_class WHERE oid = to_regclass(%s)",
                (table,),
            ).fetchone()
            if row is None or row[0] != schema:
                pytest.fail(f"{table} was not created in the test schema {schema}.")


@pytest.fixture
def rag_database(pgvector_url: str) -> Iterator[PostgresDatabase]:
    with PostgresDatabase(pgvector_url, pool_size=2, connect_timeout_s=2) as opened:
        yield opened


def add_knowledge_item(
    url: str,
    item_id: str,
    *,
    owner_node_id: str,
    active_version_tag: str,
    confidentiality: str = "internal",
) -> None:
    """Insert the Knowledge Management row the active-version join reads."""
    with psycopg.connect(url, autocommit=True) as connection:
        connection.execute(
            "INSERT INTO knowledge_item (item_id, owner_node_id, confidentiality,"
            " active_version_tag) VALUES (%s, %s, %s, %s)"
            " ON CONFLICT (item_id) DO UPDATE SET active_version_tag = EXCLUDED.active_version_tag",
            (item_id, owner_node_id, confidentiality, active_version_tag),
        )
