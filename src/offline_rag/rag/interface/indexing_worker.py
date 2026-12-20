"""The indexing worker process: indexes each chunked KnowledgeItem version (ADR 0014).

Knowledge Management writes a message on the indexing lane when chunking succeeds.
This worker reads it from that lane's queue and runs `IndexKnowledgeChunks`.
"""

import signal
import time
from collections.abc import Callable
from types import FrameType
from typing import Protocol

import structlog

from offline_rag.knowledge.application.commands import RunIngestionStep
from offline_rag.knowledge.application.errors import KnowledgeIngestionNotFoundError
from offline_rag.knowledge.application.knowledge_ingestion_queries import (
    KnowledgeIngestionQueries,
)
from offline_rag.knowledge.application.run_ingestion_step import IngestionStepOutcome
from offline_rag.rag.application.commands import IndexKnowledgeChunks
from offline_rag.rag.application.index_knowledge_chunks import IndexKnowledgeChunksHandler
from offline_rag.rag.interface.errors import UNEXPECTED_CODE
from offline_rag.shared_kernel.errors import InfrastructureError, ProjectError

log = structlog.get_logger()

RunStep = Callable[[RunIngestionStep], IngestionStepOutcome]


class IngestionConsumer(Protocol):
    """Takes the messages of one lane from the broker and settles each by its outcome."""

    def run(self, run_step: RunStep) -> None:
        """Consume messages until `stop` is called.

        Raises:
            InfrastructureError: The broker cannot be reached or the connection broke.
        """
        ...

    def stop(self) -> None:
        """Stop consuming after the message in hand is settled. Safe from any thread."""
        ...


class IndexingStep:
    """Indexes the version a message names, and decides what happens to the message.

    The message carries only the ingestion id, so the version is looked up through
    Knowledge Management's queries. Index state is RAG's own: a failed indexing
    never changes the ingestion, which is already COMPLETED.
    """

    def __init__(
        self,
        *,
        ingestion_queries: KnowledgeIngestionQueries,
        index_handler: IndexKnowledgeChunksHandler,
        max_attempts: int,
    ) -> None:
        """Create the step.

        Args:
            ingestion_queries: Finds the item and version of an ingestion.
            index_handler: Runs `IndexKnowledgeChunks`.
            max_attempts: How many times a message is tried before it is dead-lettered,
                as `WORKER_MAX_ATTEMPTS`.
        """
        self._ingestion_queries = ingestion_queries
        self._index_handler = index_handler
        self._max_attempts = max_attempts

    def run(self, command: RunIngestionStep) -> IngestionStepOutcome:
        """Index the version of the message's ingestion and return what to do with the message.

        It never raises, as the consumer requires.
        """
        structlog.contextvars.bind_contextvars(
            ingestion_id=command.ingestion_id, lane=command.lane.value, attempt=command.attempt
        )
        try:
            return self._index(command)
        except InfrastructureError as error:
            if command.attempt < self._max_attempts:
                log.warning("rag_indexing_retried", code=error.code)
                return IngestionStepOutcome.RETRY
            log.warning("rag_indexing_given_up", code=error.code)
            return IngestionStepOutcome.GIVE_UP
        except ProjectError as error:
            log.warning("rag_indexing_given_up", code=error.code)
            return IngestionStepOutcome.GIVE_UP
        except Exception:
            # A bug: the message goes to the dead-letter queue so the worker moves on.
            log.exception("rag_indexing_failed", code=UNEXPECTED_CODE)
            return IngestionStepOutcome.GIVE_UP
        finally:
            structlog.contextvars.clear_contextvars()

    def _index(self, command: RunIngestionStep) -> IngestionStepOutcome:
        try:
            ingestion = self._ingestion_queries.get_ingestion(command.ingestion_id).ingestion
        except KnowledgeIngestionNotFoundError:
            log.warning("rag_indexing_dropped", reason="ingestion_not_found")
            return IngestionStepOutcome.DONE
        self._index_handler.index(
            IndexKnowledgeChunks(
                knowledge_item_id=ingestion.item_id, version_tag=ingestion.version_tag.value
            )
        )
        return IngestionStepOutcome.DONE


class IndexingWorker:
    """Consumes the indexing lane until stopped, reconnecting when the broker drops."""

    def __init__(
        self,
        *,
        consumer: IngestionConsumer,
        indexing_step: IndexingStep,
        retry_delay_s: int,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        """Create the worker.

        Args:
            consumer: The broker connection to the indexing queue.
            indexing_step: Runs each message.
            retry_delay_s: How long to wait before reconnecting, as `WORKER_RETRY_DELAY_S`.
            sleep: Waits between reconnects; replaced in tests.
        """
        self._consumer = consumer
        self._indexing_step = indexing_step
        self._retry_delay_s = retry_delay_s
        self._sleep = sleep
        self._is_stopping = False

    def run(self) -> None:
        """Consume messages until `stop` is called."""
        while not self._is_stopping:
            try:
                self._consumer.run(self._indexing_step.run)
            except InfrastructureError as error:
                if self._is_stopping:
                    break
                log.warning(
                    "rag_indexing_worker_reconnecting",
                    code=error.code,
                    delay_s=self._retry_delay_s,
                )
                self._sleep(self._retry_delay_s)
        log.info("rag_indexing_worker_stopped")

    def stop(self) -> None:
        """Stop after the message in hand is settled. Safe from a signal handler."""
        self._is_stopping = True
        self._consumer.stop()


def run_indexing_worker(worker: IndexingWorker) -> None:
    """Run the worker in this process until SIGTERM or SIGINT."""

    def stop(signal_number: int, frame: FrameType | None) -> None:
        worker.stop()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    worker.run()
