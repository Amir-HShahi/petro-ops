"""Ports that Knowledge Management use cases depend on. Adapters live in `infrastructure/`."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Protocol

from offline_rag.knowledge.domain.document_format import DocumentFormat
from offline_rag.knowledge.domain.duplicate_detection import DuplicateFlag, VersionFingerprint
from offline_rag.knowledge.domain.extracted_content import ExtractedContent
from offline_rag.knowledge.domain.knowledge_chunk import KnowledgeChunk
from offline_rag.knowledge.domain.knowledge_ingestion import IngestionStatus, KnowledgeIngestion
from offline_rag.knowledge.domain.knowledge_item import KnowledgeItem
from offline_rag.knowledge.domain.version_tag import VersionTag
from offline_rag.shared_kernel.domain_event import DomainEvent
from offline_rag.shared_kernel.node_identifier import NodeIdentifier


class KnowledgeItemRepository(Protocol):
    """Stores KnowledgeItems whole, with all their versions."""

    def get_by_id(self, item_id: str) -> KnowledgeItem:
        """Return the item with this id.

        Raises:
            KnowledgeItemNotFoundError: No item has this id.
        """
        ...

    def add(self, item: KnowledgeItem) -> None:
        """Store a new item."""
        ...


class IngestionLane(StrEnum):
    """The worker queue a message goes to, used as its routing key (ADR 0005)."""

    TEXT = "text"
    VISION = "vision"
    CHUNKING = "chunking"
    INDEXING = "indexing"
    """Read by the RAG Core indexing worker, not by the ingestion workers (ADR 0014)."""


@dataclass(frozen=True, kw_only=True)
class OutboxMessage:
    """A message stored with the data it announces, published later by the relay (ADR 0005).

    Attributes:
        outbox_id: Unique id, also used by consumers to spot a message seen before.
        ingestion_id: The run the message is for; it is the whole payload.
        lane: Which workers receive it.
        created_at: When it was written.
    """

    outbox_id: str
    ingestion_id: str
    lane: IngestionLane
    created_at: datetime


@dataclass(frozen=True, kw_only=True)
class KnowledgeIngestionSummary:
    """An ingestion with the file it reads, for lists of recent runs (ADR 0008).

    Attributes:
        ingestion: The run.
        source_file_name: The name the file was submitted under.
        document_format: The format read from the file's content.
        duplicate_flag_count: How many DuplicateFlags the version has.
    """

    ingestion: KnowledgeIngestion
    source_file_name: str
    document_format: DocumentFormat
    duplicate_flag_count: int = 0


class KnowledgeIngestionRepository(Protocol):
    """Stores KnowledgeIngestions, writing each with its outbox message in one transaction."""

    def add_with_item(
        self,
        item: KnowledgeItem,
        ingestion: KnowledgeIngestion,
        message: OutboxMessage,
        duplicate_flags: Sequence[DuplicateFlag] = (),
    ) -> None:
        """Store a new KnowledgeItem with its first ingestion, message and flags, all together.

        Args:
            item: The new item.
            ingestion: The ingestion of its first version.
            message: The message that starts the ingestion.
            duplicate_flags: The flags found on the first version at submission.
        """
        ...

    def add_with_version(
        self,
        item: KnowledgeItem,
        ingestion: KnowledgeIngestion,
        message: OutboxMessage,
        duplicate_flags: Sequence[DuplicateFlag] = (),
    ) -> None:
        """Store an item's newest version as active, with its ingestion, message and flags.

        Args:
            item: The item, whose newest version is the one to store.
            ingestion: The ingestion of that version.
            message: The message that starts the ingestion.
            duplicate_flags: The flags found on the version when it was published.
        """
        ...

    def add(self, ingestion: KnowledgeIngestion, message: OutboxMessage) -> None:
        """Store a new ingestion of an existing version and the message that starts it."""
        ...

    def save(
        self,
        ingestion: KnowledgeIngestion,
        message: OutboxMessage | None = None,
        *,
        expected_status: IngestionStatus | None = None,
    ) -> None:
        """Store the new state of an ingestion, and the message for its next step if any.

        Args:
            ingestion: The ingestion in its new state.
            message: The message that hands it to the next workers, if any.
            expected_status: When given, store nothing unless the stored ingestion
                still has this status, so two workers cannot both start one step.

        Raises:
            IngestionStatusChangedError: The stored status is not `expected_status`.
        """
        ...

    def get_by_id(self, ingestion_id: str) -> KnowledgeIngestion:
        """Return the ingestion with this id.

        Raises:
            KnowledgeIngestionNotFoundError: No ingestion has this id.
        """
        ...

    def find_running(self, item_id: str, version_tag: VersionTag) -> KnowledgeIngestion | None:
        """Return the ingestion of this version that has not ended, if there is one."""
        ...

    def find_stalled(self, stalled_since: datetime, limit: int) -> list[KnowledgeIngestion]:
        """Return ingestions waiting for a worker whose message may have been lost.

        An ingestion counts when it is QUEUED, READING_PAGES or CHUNKING, has not changed
        since `stalled_since`, and all its messages were published before then.
        EXTRACTING runs are left out: the broker redelivers their unacked message.

        Args:
            stalled_since: The time before which nothing may have happened.
            limit: The most ingestions to return, least recently changed first.
        """
        ...

    def find_recent(self, limit: int) -> list[KnowledgeIngestionSummary]:
        """Return up to `limit` ingestions, the most recently created first."""
        ...


class Outbox(Protocol):
    """Reads and writes the messages waiting to be published to the broker (ADR 0005)."""

    def find_unpublished(self, limit: int) -> list[OutboxMessage]:
        """Return up to `limit` messages not yet published, oldest first."""
        ...

    def mark_published(self, outbox_id: str, published_at: datetime) -> None:
        """Record that the broker has stored the message."""
        ...

    def add(self, message: OutboxMessage) -> None:
        """Store a message for an ingestion without changing the ingestion."""
        ...

    def count_unpublished(self) -> int:
        """Return how many messages wait for the relay."""
        ...


class IngestionMessagePublisher(Protocol):
    """Hands ingestion messages to the broker, routed by their lane (ADR 0005)."""

    def publish(self, message: OutboxMessage) -> None:
        """Publish the message and return once the broker has stored it.

        Raises:
            MessageBrokerUnavailableError: The broker cannot be reached or did
                not confirm the message.
        """
        ...


@dataclass(frozen=True, kw_only=True)
class IngestionQueueDepth:
    """How many messages one broker queue of the ingestion workers holds (ADR 0008).

    Attributes:
        queue: The queue name, such as `ingestion` or `ingestion.dlq`.
        messages_ready: Messages waiting for a worker.
        messages_unacked: Messages a worker holds and has not acked yet.
        consumers: Workers subscribed to the queue.
    """

    queue: str
    messages_ready: int
    messages_unacked: int
    consumers: int


class IngestionQueueMonitor(Protocol):
    """Reads how full the broker queues of the ingestion workers are (ADR 0008)."""

    def get_queue_depths(self) -> list[IngestionQueueDepth]:
        """Return the depth of every ingestion queue, in a fixed order.

        A queue the broker does not have yet counts as empty.

        Raises:
            QueueMonitorUnavailableError: The broker's management API cannot be read.
        """
        ...


class NodeDirectory(Protocol):
    """Reads the Node registry of Organizational Hierarchy."""

    def has_node(self, node_id: NodeIdentifier) -> bool:
        """Return whether a Node with this id is registered."""
        ...

    def list_node_ids(self) -> list[NodeIdentifier]:
        """Return the ids of all registered Nodes, sorted."""
        ...


class SourceFileStore(Protocol):
    """Keeps the original files that were submitted (spec §17, file storage)."""

    def save(self, file_name: str, content: bytes) -> str:
        """Store a file and return the reference that finds it again."""
        ...

    def read(self, reference: str) -> bytes:
        """Return the whole file stored under `reference`.

        Raises:
            SourceFileStorageError: The file is missing or cannot be read.
        """
        ...


class DocumentParser(Protocol):
    """Reads DOC, DOCX and PDF files into text, tables and page references (spec §7.3)."""

    def parse(self, content: bytes, document_format: DocumentFormat) -> ExtractedContent:
        """Return the blocks of a file in reading order, with normalized text.

        Pages without a text layer come back without blocks; the LVM reads them.

        Raises:
            DocumentExtractionError: The file cannot be read as its format.
            DocConverterUnavailableError: A DOC file needs LibreOffice, which is missing.
            DocumentParserModelsUnavailableError: The local layout models are missing.
        """
        ...


class ExtractedContentRepository(Protocol):
    """Stores the content extracted from each KnowledgeVersion."""

    def save(self, item_id: str, version_tag: VersionTag, content: ExtractedContent) -> None:
        """Store the content of a version, replacing what was stored for it before."""
        ...

    def get(self, item_id: str, version_tag: VersionTag) -> ExtractedContent:
        """Return the content extracted from a version.

        Raises:
            ExtractedContentNotFoundError: Nothing was extracted from that version yet.
        """
        ...


class Clock(Protocol):
    """Tells the current time."""

    def now(self) -> datetime:
        """Return the current time, timezone-aware."""
        ...


class IdGenerator(Protocol):
    """Creates ids for new aggregates."""

    def new_id(self) -> str:
        """Return an id that has never been returned before."""
        ...


class EventPublisher(Protocol):
    """Hands domain events to the handlers subscribed to them."""

    def publish(self, events: Sequence[DomainEvent]) -> None:
        """Publish the events in order."""
        ...


@dataclass(frozen=True, kw_only=True)
class PageTable:
    """One table as the LVM read it from a page image.

    Attributes:
        header: The header row.
        rows: The data rows.
        row_labels: The first cell of each data row, read a second time on its own.
    """

    header: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]
    row_labels: tuple[str, ...]


@dataclass(frozen=True, kw_only=True)
class PageReading:
    """What the LVM read from one page image, in reading order.

    Attributes:
        items: Each paragraph as text and each table as a `PageTable`, in the
            order they stand on the page.
    """

    items: tuple[str | PageTable, ...]

    @property
    def tables(self) -> tuple[PageTable, ...]:
        """The tables on the page, top to bottom."""
        return tuple(item for item in self.items if isinstance(item, PageTable))


class PageRenderer(Protocol):
    """Draws a PDF page as an image for the vision models."""

    def render(self, pdf: bytes, page_number: int) -> bytes:
        """Return the page, starting at 1, as a PNG image.

        Raises:
            DocumentExtractionError: The file is not a readable PDF or has no such page.
        """
        ...


class LVM(Protocol):
    """A local vision model that reads text and tables from a page image (ADR 0002)."""

    def read_page(self, image_png: bytes) -> PageReading:
        """Return what is printed on the page.

        Raises:
            ModelUnavailableError: The local model server cannot be reached or failed.
            ModelOutputInvalidError: The model kept answering in the wrong shape.
        """
        ...

    def release(self) -> None:
        """Free the memory the model holds. It loads again on its next use.

        Only one large model fits next to the rest of the system on a 16 GB
        machine, so each model is released when its pass is done (ADR 0002).
        """
        ...


class TableOcr(Protocol):
    """A local OCR model that reads only the tables of a page image (ADR 0002)."""

    def read_tables(self, image_png: bytes) -> list[list[list[str]]]:
        """Return every table on the page as rows of cells, header row first.

        Raises:
            ModelUnavailableError: The local model server cannot be reached or failed.
        """
        ...

    def release(self) -> None:
        """Free the memory the model holds. It loads again on its next use."""
        ...


class Tokenizer(Protocol):
    """Counts tokens the way the chunk sizes are measured (ADR 0009)."""

    def count_tokens(self, text: str) -> int:
        """Return how many tokens the text has. Empty text has none."""
        ...


class KnowledgeChunkRepository(Protocol):
    """Stores the KnowledgeChunks of each KnowledgeVersion (spec §7.4)."""

    def replace(
        self, item_id: str, version_tag: VersionTag, chunks: Sequence[KnowledgeChunk]
    ) -> None:
        """Store the chunks of a version, replacing those stored for it before."""
        ...

    def list_by_version(self, item_id: str, version_tag: VersionTag) -> list[KnowledgeChunk]:
        """Return the chunks of a version in order; none if it was not chunked yet."""
        ...

    def list_active_by_owner(self, owner_node_id: NodeIdentifier) -> list[KnowledgeChunk]:
        """Return the chunks of the active version of every item the Node owns."""
        ...


class VersionFingerprintRepository(Protocol):
    """Finds versions of one Node by their hashes, for the duplicate checks (spec §7.7)."""

    def save_text_hash(
        self, item_id: str, version_tag: VersionTag, normalized_text_hash: str | None
    ) -> None:
        """Record the normalized text hash of a version, once it is chunked."""
        ...

    def find_by_content_hash(
        self, owner_node_id: NodeIdentifier, content_hash: str
    ) -> list[VersionFingerprint]:
        """Return every version, active or not, of the Node's items with this file hash."""
        ...

    def find_by_text_hash(
        self, owner_node_id: NodeIdentifier, normalized_text_hash: str
    ) -> list[VersionFingerprint]:
        """Return every version, active or not, of the Node's items with this text hash."""
        ...

    def list_active_by_owner(self, owner_node_id: NodeIdentifier) -> list[VersionFingerprint]:
        """Return the active version of every item the Node owns."""
        ...


class DuplicateFlagRepository(Protocol):
    """Stores the DuplicateFlags raised on each KnowledgeVersion (spec §7.7)."""

    def replace(
        self, item_id: str, version_tag: VersionTag, flags: Sequence[DuplicateFlag]
    ) -> None:
        """Store the flags of a version, replacing those stored for it before."""
        ...

    def list_by_version(self, item_id: str, version_tag: VersionTag) -> list[DuplicateFlag]:
        """Return the flags of a version, ordered by the id of the item each one names."""
        ...


class EmbeddingDuplicateFlagRepository(Protocol):
    """Stores the DuplicateFlags found from embeddings, apart from the lexical ones."""

    def replace_embedding_flags(
        self, item_id: str, version_tag: VersionTag, flags: Sequence[DuplicateFlag]
    ) -> None:
        """Store the embedding flags of a version, replacing only its earlier embedding flags."""
        ...

    def list_embedding_flags(self, item_id: str, version_tag: VersionTag) -> list[DuplicateFlag]:
        """Return the embedding flags of a version, ordered by the item each one names."""
        ...
