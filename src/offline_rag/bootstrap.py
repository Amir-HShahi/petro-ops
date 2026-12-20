"""Wires ports to adapters. The only place that picks adapters and configures logging."""

import logging
import sys
from dataclasses import dataclass

import pika
import structlog
from fastapi import APIRouter

from offline_rag.issue.application.accept_sub_issue_candidates import (
    AcceptSubIssueCandidatesHandler,
)
from offline_rag.issue.application.add_sub_issue import AddSubIssueHandler
from offline_rag.issue.application.add_sub_issue_dependency import AddSubIssueDependencyHandler
from offline_rag.issue.application.change_issue_status import ChangeIssueStatusHandler
from offline_rag.issue.application.decompose_issue import DecomposeIssueHandler
from offline_rag.issue.application.issue_queries import IssueQueries
from offline_rag.issue.application.move_sub_issue import MoveSubIssueHandler
from offline_rag.issue.application.raise_issue import RaiseIssueHandler
from offline_rag.issue.application.remove_sub_issue_dependency import (
    RemoveSubIssueDependencyHandler,
)
from offline_rag.issue.application.resolve_issue import ResolveIssueHandler
from offline_rag.issue.application.set_issue_priority import SetIssuePriorityHandler
from offline_rag.issue.domain.similar_issue import SimilarIssueDetector
from offline_rag.issue.infrastructure.knowledge_management_reader import (
    KnowledgeManagementReader,
)
from offline_rag.issue.infrastructure.ollama_issue_decomposer import OllamaIssueDecomposer
from offline_rag.issue.infrastructure.organization_node_directory import (
    OrganizationNodeDirectory as IssueNodeDirectory,
)
from offline_rag.issue.infrastructure.postgres_database import (
    PostgresDatabase as IssueDatabase,
)
from offline_rag.issue.infrastructure.postgres_issue_repository import PostgresIssueRepository
from offline_rag.issue.interface.api import IssueRouteHandlers, create_issue_router
from offline_rag.knowledge.application.check_embedding_duplicates import (
    CheckEmbeddingDuplicatesHandler,
)
from offline_rag.knowledge.application.chunk_knowledge_content import (
    ChunkingSizes,
    ChunkKnowledgeContentHandler,
)
from offline_rag.knowledge.application.extract_knowledge_content import (
    ExtractKnowledgeContentHandler,
)
from offline_rag.knowledge.application.fail_knowledge_ingestion import (
    FailKnowledgeIngestionHandler,
)
from offline_rag.knowledge.application.knowledge_ingestion_queries import (
    KnowledgeIngestionQueries,
)
from offline_rag.knowledge.application.ports import IngestionLane
from offline_rag.knowledge.application.publish_knowledge_version import (
    PublishKnowledgeVersionHandler,
)
from offline_rag.knowledge.application.publish_outbox_messages import (
    PublishOutboxMessagesHandler,
)
from offline_rag.knowledge.application.read_pages_with_lvm import ReadPagesWithLvmHandler
from offline_rag.knowledge.application.reconcile_knowledge_ingestions import (
    ReconcileKnowledgeIngestionsHandler,
)
from offline_rag.knowledge.application.reingest_knowledge_item import (
    ReingestKnowledgeItemHandler,
)
from offline_rag.knowledge.application.run_ingestion_step import RunIngestionStepHandler
from offline_rag.knowledge.application.submit_knowledge_item import SubmitKnowledgeItemHandler
from offline_rag.knowledge.domain.duplicate_detection import DuplicateDetector
from offline_rag.knowledge.infrastructure.approximate_tokenizer import ApproximateTokenizer
from offline_rag.knowledge.infrastructure.docling_document_parser import DoclingDocumentParser
from offline_rag.knowledge.infrastructure.in_process_event_publisher import (
    InProcessEventPublisher,
)
from offline_rag.knowledge.infrastructure.libreoffice_doc_converter import (
    LibreOfficeDocConverter,
)
from offline_rag.knowledge.infrastructure.local_source_file_store import LocalSourceFileStore
from offline_rag.knowledge.infrastructure.model_registry import load_registered_prompt
from offline_rag.knowledge.infrastructure.ollama_client import OllamaClient
from offline_rag.knowledge.infrastructure.ollama_lvm import OllamaLvm
from offline_rag.knowledge.infrastructure.ollama_table_ocr import OllamaTableOcr
from offline_rag.knowledge.infrastructure.organization_node_directory import (
    OrganizationNodeDirectory,
)
from offline_rag.knowledge.infrastructure.pdfium_page_renderer import PdfiumPageRenderer
from offline_rag.knowledge.infrastructure.postgres_database import PostgresDatabase
from offline_rag.knowledge.infrastructure.postgres_duplicate_flag_repository import (
    PostgresDuplicateFlagRepository,
)
from offline_rag.knowledge.infrastructure.postgres_embedding_duplicate_flag_repository import (
    PostgresEmbeddingDuplicateFlagRepository,
)
from offline_rag.knowledge.infrastructure.postgres_extracted_content_repository import (
    PostgresExtractedContentRepository,
)
from offline_rag.knowledge.infrastructure.postgres_knowledge_chunk_repository import (
    PostgresKnowledgeChunkRepository,
)
from offline_rag.knowledge.infrastructure.postgres_knowledge_ingestion_repository import (
    PostgresKnowledgeIngestionRepository,
)
from offline_rag.knowledge.infrastructure.postgres_knowledge_item_repository import (
    PostgresKnowledgeItemRepository,
)
from offline_rag.knowledge.infrastructure.postgres_outbox import PostgresOutbox
from offline_rag.knowledge.infrastructure.postgres_version_fingerprint_repository import (
    PostgresVersionFingerprintRepository,
)
from offline_rag.knowledge.infrastructure.rabbitmq_ingestion_consumer import (
    RabbitMqIngestionConsumer,
)
from offline_rag.knowledge.infrastructure.rabbitmq_ingestion_message_publisher import (
    RabbitMqIngestionMessagePublisher,
)
from offline_rag.knowledge.infrastructure.rabbitmq_management_queue_monitor import (
    RabbitMqManagementQueueMonitor,
)
from offline_rag.knowledge.infrastructure.system_clock import SystemClock
from offline_rag.knowledge.infrastructure.uuid_id_generator import UuidIdGenerator
from offline_rag.organization.application.define_transfer_rule import DefineTransferRuleHandler
from offline_rag.organization.application.hierarchy_queries import HierarchyQueries
from offline_rag.organization.application.node_queries import NodeQueries
from offline_rag.organization.application.register_node import RegisterNodeHandler
from offline_rag.organization.infrastructure.postgres_database import (
    PostgresDatabase as OrganizationDatabase,
)
from offline_rag.organization.infrastructure.postgres_layer_repository import (
    PostgresLayerRepository,
)
from offline_rag.organization.infrastructure.postgres_node_repository import (
    PostgresNodeRepository,
)
from offline_rag.organization.interface.api import create_organization_router
from offline_rag.rag.application.index_knowledge_chunks import IndexKnowledgeChunksHandler
from offline_rag.rag.application.ports import AnswerGenerator, Embedder, Reranker
from offline_rag.rag.application.request_grounded_answer import RequestGroundedAnswerHandler
from offline_rag.rag.infrastructure.cross_encoder_reranker import CrossEncoderReranker
from offline_rag.rag.infrastructure.knowledge_chunk_source import KnowledgeChunkSource
from offline_rag.rag.infrastructure.knowledge_duplicate_reporter import PgVectorDuplicateReporter
from offline_rag.rag.infrastructure.model_registry import load_model
from offline_rag.rag.infrastructure.ollama_answer_generator import OllamaAnswerGenerator
from offline_rag.rag.infrastructure.ollama_embedder import OllamaEmbedder
from offline_rag.rag.infrastructure.organization_node_hierarchy import OrganizationNodeHierarchy
from offline_rag.rag.infrastructure.postgres_database import PostgresDatabase as RagDatabase
from offline_rag.rag.infrastructure.postgres_vector_index import PgVectorIndex
from offline_rag.rag.interface.api import RagRouteHandlers, create_rag_router
from offline_rag.rag.interface.cli import RagCliHandlers
from offline_rag.rag.interface.cli import main as rag_cli_main
from offline_rag.rag.interface.indexing_worker import IndexingStep, IndexingWorker
from offline_rag.settings import Settings

SOURCE_FILES_DIR_NAME = "source_files"


@dataclass(frozen=True, kw_only=True)
class OrganizationWiring:
    """The Organizational Hierarchy use cases and queries, and the connection they share."""

    register_node_handler: RegisterNodeHandler
    define_transfer_rule_handler: DefineTransferRuleHandler
    node_queries: NodeQueries
    hierarchy_queries: HierarchyQueries
    database: OrganizationDatabase

    def close(self) -> None:
        """Close the database pool."""
        self.database.close()


@dataclass(frozen=True, kw_only=True)
class KnowledgeWiring:
    """The Knowledge Management use cases and queries, and the connections they share."""

    submit_handler: SubmitKnowledgeItemHandler
    publish_version_handler: PublishKnowledgeVersionHandler
    extract_handler: ExtractKnowledgeContentHandler
    read_pages_handler: ReadPagesWithLvmHandler
    chunk_handler: ChunkKnowledgeContentHandler
    reingest_handler: ReingestKnowledgeItemHandler
    fail_handler: FailKnowledgeIngestionHandler
    reconcile_handler: ReconcileKnowledgeIngestionsHandler
    publish_handler: PublishOutboxMessagesHandler
    run_step_handler: RunIngestionStepHandler
    queries: KnowledgeIngestionQueries
    ingestion_repository: PostgresKnowledgeIngestionRepository
    database: PostgresDatabase
    message_publisher: RabbitMqIngestionMessagePublisher
    organization: OrganizationWiring

    def close(self) -> None:
        """Close the database pools and the broker connection."""
        self.message_publisher.close()
        self.database.close()
        self.organization.close()


@dataclass(frozen=True, kw_only=True)
class IssueWiring:
    """The Issue Management use cases and queries, and the connections they share.

    It reads Nodes through Organizational Hierarchy and knowledge through Knowledge
    Management, so it holds their wiring too.
    """

    raise_issue_handler: RaiseIssueHandler
    add_sub_issue_handler: AddSubIssueHandler
    decompose_issue_handler: DecomposeIssueHandler
    accept_sub_issue_candidates_handler: AcceptSubIssueCandidatesHandler
    set_priority_handler: SetIssuePriorityHandler
    move_sub_issue_handler: MoveSubIssueHandler
    add_dependency_handler: AddSubIssueDependencyHandler
    remove_dependency_handler: RemoveSubIssueDependencyHandler
    change_status_handler: ChangeIssueStatusHandler
    resolve_issue_handler: ResolveIssueHandler
    queries: IssueQueries
    database: IssueDatabase
    knowledge: KnowledgeWiring
    owns_knowledge: bool = True

    def close(self) -> None:
        """Close the database pool, and the knowledge wiring when it was built for this one."""
        self.database.close()
        if self.owns_knowledge:
            self.knowledge.close()


@dataclass(frozen=True, kw_only=True)
class RagWiring:
    """The RAG Core use cases, the index they share and its connection pool.

    It reads chunks through Knowledge Management and Nodes through Organizational
    Hierarchy. Their wiring is passed in and closed by whoever built it.
    """

    index_chunks_handler: IndexKnowledgeChunksHandler
    request_answer_handler: RequestGroundedAnswerHandler
    chunk_source: KnowledgeChunkSource
    vector_index: PgVectorIndex
    database: RagDatabase

    def close(self) -> None:
        """Close the database pool."""
        self.database.close()


def configure_logging(settings: Settings) -> None:
    """Write JSON log lines to stderr, so stdout stays free for command output."""
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.processors.format_exc_info,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(
            logging.getLevelNamesMapping()[settings.log_level.upper()]
        ),
        logger_factory=structlog.PrintLoggerFactory(file=sys.stderr),
        cache_logger_on_first_use=False,
    )


def build_knowledge(settings: Settings) -> KnowledgeWiring:
    """Return Knowledge Management on Postgres, local files, local parsers and local models.

    Submitting queues a KnowledgeIngestion; the workers run its steps (ADR 0005).
    Chunk sizes and duplicate thresholds come from `Settings` (ADR 0009, ADR 0010).
    """
    database = PostgresDatabase(
        settings.database_url,
        pool_size=settings.database_pool_size,
        connect_timeout_s=settings.database_connect_timeout_s,
    )
    knowledge_item_repository = PostgresKnowledgeItemRepository(database)
    extracted_content_repository = PostgresExtractedContentRepository(database)
    ingestion_repository = PostgresKnowledgeIngestionRepository(database)
    chunk_repository = PostgresKnowledgeChunkRepository(database)
    fingerprint_repository = PostgresVersionFingerprintRepository(database)
    duplicate_flag_repository = PostgresDuplicateFlagRepository(database)
    detector = DuplicateDetector(
        overlap_chunk_similarity=settings.overlap_chunk_similarity,
        ambiguous_from_similarity=settings.overlap_ambiguous_from_similarity,
        min_chunk_share=settings.overlap_min_chunk_share,
    )
    source_file_store = LocalSourceFileStore(settings.data_dir / SOURCE_FILES_DIR_NAME)
    clock = SystemClock()
    id_generator = UuidIdGenerator()
    event_publisher = InProcessEventPublisher()
    extract_handler = ExtractKnowledgeContentHandler(
        ingestion_repository=ingestion_repository,
        repository=knowledge_item_repository,
        source_file_store=source_file_store,
        parser=DoclingDocumentParser(
            models_dir=settings.docling_models_dir,
            doc_converter=LibreOfficeDocConverter(
                soffice_path=settings.libreoffice_path,
                timeout_s=settings.doc_conversion_timeout_s,
            ),
        ),
        extracted_content_repository=extracted_content_repository,
        clock=clock,
        id_generator=id_generator,
        event_publisher=event_publisher,
        min_page_text_chars=settings.min_page_text_chars,
    )

    model_client = OllamaClient(base_url=settings.ollama_url, timeout_s=settings.model_timeout_s)
    registries = {
        "prompts_dir": settings.prompts_dir,
        "model_manifest_path": settings.model_manifest_path,
    }
    read_pages_handler = ReadPagesWithLvmHandler(
        ingestion_repository=ingestion_repository,
        repository=knowledge_item_repository,
        source_file_store=source_file_store,
        extracted_content_repository=extracted_content_repository,
        page_renderer=PdfiumPageRenderer(dpi=settings.page_render_dpi),
        lvm=OllamaLvm(
            client=model_client,
            prompt=load_registered_prompt(task="page_reading", **registries),
            max_attempts=settings.lvm_max_attempts,
        ),
        table_ocr=OllamaTableOcr(
            client=model_client,
            prompt=load_registered_prompt(task="table_ocr", **registries),
        ),
        clock=clock,
        id_generator=id_generator,
        event_publisher=event_publisher,
        min_page_text_chars=settings.min_page_text_chars,
    )
    chunk_handler = ChunkKnowledgeContentHandler(
        ingestion_repository=ingestion_repository,
        repository=knowledge_item_repository,
        extracted_content_repository=extracted_content_repository,
        chunk_repository=chunk_repository,
        fingerprint_repository=fingerprint_repository,
        duplicate_flag_repository=duplicate_flag_repository,
        tokenizer=ApproximateTokenizer(),
        detector=detector,
        clock=clock,
        event_publisher=event_publisher,
        sizes=ChunkingSizes(
            target_tokens=settings.chunk_target_tokens,
            max_tokens=settings.chunk_max_tokens,
            overlap_share=settings.chunk_overlap_share,
        ),
        words_per_shingle=settings.duplicate_shingle_words,
    )

    # Submitting checks the owner Node against Organizational Hierarchy (spec §6.1).
    organization = build_organization(settings)
    node_directory = OrganizationNodeDirectory(organization.node_queries)
    submit_handler = SubmitKnowledgeItemHandler(
        ingestion_repository=ingestion_repository,
        node_directory=node_directory,
        source_file_store=source_file_store,
        fingerprint_repository=fingerprint_repository,
        detector=detector,
        clock=clock,
        id_generator=id_generator,
        event_publisher=event_publisher,
        max_file_mb=settings.max_file_mb,
    )
    fail_handler = FailKnowledgeIngestionHandler(
        ingestion_repository=ingestion_repository, clock=clock
    )
    outbox = PostgresOutbox(database)
    # Connects on the first publish, so commands that publish nothing need no broker.
    message_publisher = RabbitMqIngestionMessagePublisher(settings.rabbitmq_url)
    return KnowledgeWiring(
        submit_handler=submit_handler,
        publish_version_handler=PublishKnowledgeVersionHandler(
            ingestion_repository=ingestion_repository,
            repository=knowledge_item_repository,
            source_file_store=source_file_store,
            fingerprint_repository=fingerprint_repository,
            detector=detector,
            clock=clock,
            id_generator=id_generator,
            event_publisher=event_publisher,
            max_file_mb=settings.max_file_mb,
        ),
        extract_handler=extract_handler,
        read_pages_handler=read_pages_handler,
        chunk_handler=chunk_handler,
        reingest_handler=ReingestKnowledgeItemHandler(
            ingestion_repository=ingestion_repository,
            repository=knowledge_item_repository,
            clock=clock,
            id_generator=id_generator,
        ),
        fail_handler=fail_handler,
        reconcile_handler=ReconcileKnowledgeIngestionsHandler(
            ingestion_repository=ingestion_repository,
            outbox=outbox,
            clock=clock,
            id_generator=id_generator,
            reconcile_after_s=settings.reconcile_after_s,
        ),
        publish_handler=PublishOutboxMessagesHandler(
            outbox=outbox, publisher=message_publisher, clock=clock
        ),
        run_step_handler=RunIngestionStepHandler(
            extract_handler=extract_handler,
            read_pages_handler=read_pages_handler,
            chunk_handler=chunk_handler,
            fail_handler=fail_handler,
            max_attempts=settings.worker_max_attempts,
        ),
        queries=KnowledgeIngestionQueries(
            ingestion_repository=ingestion_repository,
            repository=knowledge_item_repository,
            extracted_content_repository=extracted_content_repository,
            chunk_repository=chunk_repository,
            duplicate_flag_repository=duplicate_flag_repository,
            outbox=outbox,
            node_directory=node_directory,
            queue_monitor=RabbitMqManagementQueueMonitor(
                settings.rabbitmq_management_url,
                virtual_host=pika.URLParameters(settings.rabbitmq_url).virtual_host,
            ),
        ),
        ingestion_repository=ingestion_repository,
        database=database,
        message_publisher=message_publisher,
        organization=organization,
    )


def build_organization(settings: Settings) -> OrganizationWiring:
    """Return Organizational Hierarchy on Postgres (ADR 0004)."""
    database = OrganizationDatabase(
        settings.database_url,
        pool_size=settings.database_pool_size,
        connect_timeout_s=settings.database_connect_timeout_s,
    )
    node_repository = PostgresNodeRepository(database)
    layer_repository = PostgresLayerRepository(database)
    clock = SystemClock()
    event_publisher = InProcessEventPublisher()
    return OrganizationWiring(
        register_node_handler=RegisterNodeHandler(
            node_repository=node_repository,
            layer_repository=layer_repository,
            clock=clock,
            event_publisher=event_publisher,
        ),
        define_transfer_rule_handler=DefineTransferRuleHandler(
            layer_repository=layer_repository,
            clock=clock,
            event_publisher=event_publisher,
        ),
        node_queries=NodeQueries(node_repository=node_repository),
        hierarchy_queries=HierarchyQueries(
            layer_repository=layer_repository, node_repository=node_repository
        ),
        database=database,
    )


def build_issue(settings: Settings, *, knowledge: KnowledgeWiring | None = None) -> IssueWiring:
    """Return Issue Management on Postgres (ADR 0004).

    Args:
        settings: The settings to build from.
        knowledge: Knowledge Management wiring to reuse, such as the API's. When None,
            one is built and closed with the Issue wiring.
    """
    database = IssueDatabase(
        settings.database_url,
        pool_size=settings.database_pool_size,
        connect_timeout_s=settings.database_connect_timeout_s,
    )
    issue_repository = PostgresIssueRepository(database)
    clock = SystemClock()
    id_generator = UuidIdGenerator()
    event_publisher = InProcessEventPublisher()
    # An Issue's owner Node is checked against Organizational Hierarchy (spec §12), and
    # its decomposition reads the chunks of KnowledgeItems (spec §12.5). Knowledge
    # Management already holds the Organizational Hierarchy wiring, so it is reused.
    owns_knowledge = knowledge is None
    if knowledge is None:
        knowledge = build_knowledge(settings)
    return IssueWiring(
        raise_issue_handler=RaiseIssueHandler(
            issue_repository=issue_repository,
            node_directory=IssueNodeDirectory(knowledge.organization.node_queries),
            clock=clock,
            id_generator=id_generator,
            event_publisher=event_publisher,
            detector=SimilarIssueDetector(
                duplicate_from=settings.similar_issue_duplicate_from,
                overlap_from=settings.similar_issue_overlap_from,
            ),
        ),
        add_sub_issue_handler=AddSubIssueHandler(
            issue_repository=issue_repository,
            clock=clock,
            id_generator=id_generator,
            event_publisher=event_publisher,
        ),
        decompose_issue_handler=DecomposeIssueHandler(
            issue_repository=issue_repository,
            knowledge_reader=KnowledgeManagementReader(knowledge.queries),
            decomposer=OllamaIssueDecomposer(
                base_url=settings.ollama_url,
                timeout_s=settings.model_timeout_s,
                prompts_dir=settings.prompts_dir,
                model_manifest_path=settings.model_manifest_path,
            ),
        ),
        accept_sub_issue_candidates_handler=AcceptSubIssueCandidatesHandler(
            issue_repository=issue_repository,
            clock=clock,
            id_generator=id_generator,
            event_publisher=event_publisher,
        ),
        set_priority_handler=SetIssuePriorityHandler(
            issue_repository=issue_repository, clock=clock, event_publisher=event_publisher
        ),
        move_sub_issue_handler=MoveSubIssueHandler(
            issue_repository=issue_repository, clock=clock, event_publisher=event_publisher
        ),
        add_dependency_handler=AddSubIssueDependencyHandler(
            issue_repository=issue_repository, clock=clock, event_publisher=event_publisher
        ),
        remove_dependency_handler=RemoveSubIssueDependencyHandler(
            issue_repository=issue_repository, clock=clock, event_publisher=event_publisher
        ),
        change_status_handler=ChangeIssueStatusHandler(
            issue_repository=issue_repository, clock=clock, event_publisher=event_publisher
        ),
        resolve_issue_handler=ResolveIssueHandler(
            issue_repository=issue_repository, clock=clock, event_publisher=event_publisher
        ),
        queries=IssueQueries(issue_repository=issue_repository),
        database=database,
        knowledge=knowledge,
        owns_knowledge=owns_knowledge,
    )


def build_organization_router(organization: OrganizationWiring) -> APIRouter:
    """Return the Organizational Hierarchy routes to mount on the API (ADR 0011).

    The routes are built here because Knowledge Management may not import the
    interface of another context.
    """
    return create_organization_router(
        register_node_handler=organization.register_node_handler,
        define_transfer_rule_handler=organization.define_transfer_rule_handler,
        queries=organization.hierarchy_queries,
    )


def build_issue_router(issue: IssueWiring) -> APIRouter:
    """Return the Issue Management routes to mount on the API (ADR 0013).

    The routes are built here because Knowledge Management may not import the
    interface of another context.
    """
    return create_issue_router(
        IssueRouteHandlers(
            raise_issue=issue.raise_issue_handler,
            add_sub_issue=issue.add_sub_issue_handler,
            decompose_issue=issue.decompose_issue_handler,
            accept_sub_issue_candidates=issue.accept_sub_issue_candidates_handler,
            set_priority=issue.set_priority_handler,
            move_sub_issue=issue.move_sub_issue_handler,
            add_dependency=issue.add_dependency_handler,
            remove_dependency=issue.remove_dependency_handler,
            change_status=issue.change_status_handler,
            resolve_issue=issue.resolve_issue_handler,
            queries=issue.queries,
        )
    )


def build_ingestion_consumer(settings: Settings, lane: IngestionLane) -> RabbitMqIngestionConsumer:
    """Return the broker consumer for the workers of one lane (ADR 0005)."""
    return RabbitMqIngestionConsumer(
        settings.rabbitmq_url,
        lane=lane,
        prefetch_count=settings.worker_prefetch_count,
        retry_delay_s=settings.worker_retry_delay_s,
    )


def build_rag(
    settings: Settings,
    *,
    knowledge: KnowledgeWiring,
    organization: OrganizationWiring,
    embedder: Embedder | None = None,
    answer_generator: AnswerGenerator | None = None,
) -> RagWiring:
    """Return the RAG Core on pgvector and local Ollama models (ADR 0014).

    Args:
        settings: The settings to build from.
        knowledge: Knowledge Management wiring, read for chunks and told about duplicates.
        organization: Organizational Hierarchy wiring, read for the Node hierarchy.
        embedder: Replaces the Ollama embedder, such as a fake in the smoke test.
        answer_generator: Replaces the Ollama answer generator, such as a fake in the
            smoke test.
    """
    database = RagDatabase(
        settings.database_url,
        pool_size=settings.database_pool_size,
        connect_timeout_s=settings.database_connect_timeout_s,
    )
    embedding_model = load_model(role="embedding", model_manifest_path=settings.model_manifest_path)
    vector_index = PgVectorIndex(database, embedding_model=embedding_model.name)
    if embedder is None:
        embedder = OllamaEmbedder(
            base_url=settings.ollama_url,
            timeout_s=settings.model_timeout_s,
            model_manifest_path=settings.model_manifest_path,
        )
    if answer_generator is None:
        answer_generator = OllamaAnswerGenerator(
            base_url=settings.ollama_url,
            timeout_s=settings.model_timeout_s,
            prompts_dir=settings.prompts_dir,
            model_manifest_path=settings.model_manifest_path,
            max_attempts=settings.answer_max_attempts,
        )
    reranker: Reranker | None = None
    if settings.reranker_is_enabled:
        reranker = CrossEncoderReranker(model_dir=settings.reranker_model_dir)

    # The embedding duplicate check is Knowledge Management's use case; RAG only
    # measures similarity in its index and hands the pairs over (F10, ADR 0010).
    check_embedding_duplicates = CheckEmbeddingDuplicatesHandler(
        flag_repository=PostgresEmbeddingDuplicateFlagRepository(knowledge.database),
        clock=SystemClock(),
        event_publisher=InProcessEventPublisher(),
        duplicate_from_similarity=settings.embedding_duplicate_from_similarity,
        overlap_from_similarity=settings.embedding_overlap_from_similarity,
        min_chunk_share=settings.overlap_min_chunk_share,
    )
    chunk_source = KnowledgeChunkSource(knowledge.queries)
    return RagWiring(
        index_chunks_handler=IndexKnowledgeChunksHandler(
            chunk_source=chunk_source,
            embedder=embedder,
            vector_index=vector_index,
            clock=SystemClock(),
            event_publisher=InProcessEventPublisher(),
            batch_size=settings.embedding_batch_size,
            duplicate_reporter=PgVectorDuplicateReporter(
                database,
                check_embedding_duplicates,
                overlap_from_similarity=settings.embedding_overlap_from_similarity,
            ),
        ),
        request_answer_handler=RequestGroundedAnswerHandler(
            node_hierarchy=OrganizationNodeHierarchy(organization.hierarchy_queries),
            embedder=embedder,
            vector_index=vector_index,
            answer_generator=answer_generator,
            reranker=reranker,
            vector_candidates=settings.retrieval_vector_candidates,
            keyword_candidates=settings.retrieval_keyword_candidates,
            rrf_k=settings.retrieval_rrf_k,
            top_k=settings.retrieval_top_k,
            reranker_candidates=settings.reranker_candidates,
            context_max_tokens=settings.rag_context_max_tokens,
        ),
        chunk_source=chunk_source,
        vector_index=vector_index,
        database=database,
    )


def build_rag_router(rag: RagWiring) -> APIRouter:
    """Return the RAG Core routes to mount on the API.

    The routes are built here because Knowledge Management may not import the
    interface of another context.
    """
    return create_rag_router(
        RagRouteHandlers(request_answer=rag.request_answer_handler, index_status=rag.vector_index)
    )


def build_indexing_step(
    settings: Settings, *, knowledge: KnowledgeWiring, rag: RagWiring
) -> IndexingStep:
    """Return the step that indexes the version named by an indexing-lane message."""
    return IndexingStep(
        ingestion_queries=knowledge.queries,
        index_handler=rag.index_chunks_handler,
        max_attempts=settings.worker_max_attempts,
    )


def build_indexing_worker(
    settings: Settings, *, knowledge: KnowledgeWiring, rag: RagWiring
) -> IndexingWorker:
    """Return the worker that consumes the indexing lane (ADR 0005, ADR 0014)."""
    return IndexingWorker(
        consumer=build_ingestion_consumer(settings, IngestionLane.INDEXING),
        indexing_step=build_indexing_step(settings, knowledge=knowledge, rag=rag),
        retry_delay_s=settings.worker_retry_delay_s,
    )


def build_rag_cli_handlers(settings: Settings) -> RagCliHandlers:
    """Return what the `rag` commands call, closing every connection when done."""
    configure_logging(settings)
    knowledge = build_knowledge(settings)
    try:
        rag = build_rag(settings, knowledge=knowledge, organization=knowledge.organization)
    except BaseException:
        knowledge.close()
        raise

    def close() -> None:
        try:
            rag.close()
        finally:
            knowledge.close()

    return RagCliHandlers(
        request_answer=rag.request_answer_handler,
        index_chunks=rag.index_chunks_handler,
        chunk_source=rag.chunk_source,
        indexing_worker=lambda: build_indexing_worker(settings, knowledge=knowledge, rag=rag),
        close=close,
    )


def run_rag_cli() -> None:
    """Run the `rag` console script."""
    sys.exit(rag_cli_main(build_handlers=build_rag_cli_handlers))
