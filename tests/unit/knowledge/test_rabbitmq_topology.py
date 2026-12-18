from offline_rag.knowledge.application.ports import IngestionLane
from offline_rag.knowledge.infrastructure.rabbitmq_topology import (
    INGESTION_EXCHANGE,
    QUEUE_BY_LANE,
    RETRY_QUEUE,
    declare_ingestion_topology,
)


class _RecordingChannel:
    def __init__(self) -> None:
        self.queues: dict[str, dict[str, object] | None] = {}
        self.bindings: list[tuple[str, str, str | None]] = []

    def exchange_declare(self, exchange: str, exchange_type: object, *, durable: bool) -> None:
        pass

    def queue_declare(
        self, queue: str, *, durable: bool, arguments: dict[str, object] | None = None
    ) -> None:
        self.queues[queue] = arguments

    def queue_bind(self, queue: str, exchange: str, routing_key: str | None = None) -> None:
        self.bindings.append((queue, exchange, routing_key))


def test_every_lane_has_its_own_queue_when_lanes_are_listed():
    assert set(QUEUE_BY_LANE) == set(IngestionLane)
    assert len(set(QUEUE_BY_LANE.values())) == len(IngestionLane)


def test_indexing_queue_is_bound_by_its_lane_when_topology_is_declared():
    channel = _RecordingChannel()

    declare_ingestion_topology(channel)  # type: ignore[arg-type]

    assert ("ingestion.indexing", INGESTION_EXCHANGE, "indexing") in channel.bindings


def test_retried_messages_return_to_the_ingestion_exchange_when_topology_is_declared():
    channel = _RecordingChannel()

    declare_ingestion_topology(channel)  # type: ignore[arg-type]

    assert channel.queues[RETRY_QUEUE] == {"x-dead-letter-exchange": INGESTION_EXCHANGE}
