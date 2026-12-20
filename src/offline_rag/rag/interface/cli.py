"""Command line entry point for the RAG Core.

Commands are `rag ask`, `rag reindex` and `rag worker run`. Results are printed to stdout as JSON;
errors go to stderr as Problem Details, and log lines go to stderr as JSON.
`main` takes a factory for the handlers, so `bootstrap.py` decides the adapters.
"""

import argparse
import json
import sys
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, TextIO

import structlog

from offline_rag.rag.application.commands import IndexKnowledgeChunks
from offline_rag.rag.application.index_knowledge_chunks import IndexKnowledgeChunksHandler
from offline_rag.rag.application.ports import ChunkSource
from offline_rag.rag.application.request_grounded_answer import RequestGroundedAnswerHandler
from offline_rag.rag.domain.errors import FilterInvalidError
from offline_rag.rag.interface.errors import problem_for_unexpected_error, problem_from_error
from offline_rag.rag.interface.indexing_worker import IndexingWorker, run_indexing_worker
from offline_rag.rag.interface.response_bodies import grounded_answer_body, grounded_answer_command
from offline_rag.settings import Settings
from offline_rag.shared_kernel.errors import ProjectError

log = structlog.get_logger()

EXIT_OK = 0
EXIT_FAILED = 1


@dataclass(frozen=True, kw_only=True)
class RagCliHandlers:
    """The use cases the commands call, and how to release what they hold."""

    request_answer: RequestGroundedAnswerHandler
    index_chunks: IndexKnowledgeChunksHandler
    chunk_source: ChunkSource
    indexing_worker: Callable[[], IndexingWorker]
    close: Callable[[], None]


Command = Callable[[argparse.Namespace, RagCliHandlers], dict[str, Any]]
HandlersFactory = Callable[[Settings], RagCliHandlers]


def build_parser() -> argparse.ArgumentParser:
    """Return the parser for all RAG Core commands."""
    parser = argparse.ArgumentParser(prog="rag", description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)

    ask = commands.add_parser("ask", help="Ask a Node a question and print the cited answer.")
    ask.add_argument("--node", required=True, help="Id of the Node that asks.")
    ask.add_argument("--document-type", help="Only search items of this type, such as PDF.")
    ask.add_argument("--from-date", help="Only search items dated on or after this day.")
    ask.add_argument("--to-date", help="Only search items dated on or before this day.")
    ask.add_argument(
        "--metadata",
        action="append",
        default=[],
        metavar="NAME=VALUE",
        help="Only search items with this metadata value. Repeat for more.",
    )
    ask.add_argument("question")

    reindex = commands.add_parser(
        "reindex", help="Index the active version of every KnowledgeItem again."
    )
    reindex.add_argument("--item", help="Index only this KnowledgeItem.")

    worker = commands.add_parser("worker", help="Run the indexing worker.")
    worker_commands = worker.add_subparsers(dest="worker_command", required=True)
    worker_commands.add_parser(
        "run", help="Index each chunked KnowledgeItem version until SIGTERM or SIGINT."
    )
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    build_handlers: HandlersFactory,
    settings: Settings | None = None,
) -> int:
    """Run one command and return the process exit code."""
    arguments = build_parser().parse_args(argv)
    settings = settings or Settings()
    request_id = uuid.uuid4().hex[:8]
    structlog.contextvars.bind_contextvars(request_id=request_id)
    commands: dict[str, Command] = {"ask": _ask, "reindex": _reindex, "worker": _run_worker}

    handlers: RagCliHandlers | None = None
    try:
        handlers = build_handlers(settings)
        result = commands[arguments.command](arguments, handlers)
    except ProjectError as error:
        log.exception("command_failed", code=error.code)
        _write_json(sys.stderr, problem_from_error(error, request_id=request_id))
        return EXIT_FAILED
    except Exception:
        log.exception("command_failed", code="UNEXPECTED_ERROR")
        _write_json(sys.stderr, problem_for_unexpected_error(request_id=request_id))
        return EXIT_FAILED
    finally:
        if handlers is not None:
            handlers.close()
        structlog.contextvars.unbind_contextvars("request_id")

    _write_json(sys.stdout, result)
    return EXIT_OK


def _ask(arguments: argparse.Namespace, handlers: RagCliHandlers) -> dict[str, Any]:
    command = grounded_answer_command(
        node_id=arguments.node,
        question=arguments.question,
        document_type=arguments.document_type,
        from_date=arguments.from_date,
        to_date=arguments.to_date,
        metadata=_metadata(arguments.metadata),
    )
    return grounded_answer_body(handlers.request_answer.answer(command))


def _reindex(arguments: argparse.Namespace, handlers: RagCliHandlers) -> dict[str, Any]:
    versions = [
        (item_id, version_tag)
        for item_id, version_tag in handlers.chunk_source.active_versions()
        if arguments.item is None or item_id == arguments.item
    ]
    indexed = []
    for item_id, version_tag in versions:
        chunk_count = handlers.index_chunks.index(
            IndexKnowledgeChunks(knowledge_item_id=item_id, version_tag=version_tag)
        )
        indexed.append(
            {"knowledge_item_id": item_id, "version": version_tag, "chunk_count": chunk_count}
        )
    return {
        "indexed_version_count": len(indexed),
        "indexed_chunk_count": sum(entry["chunk_count"] for entry in indexed),
        "indexed": indexed,
    }


def _run_worker(arguments: argparse.Namespace, handlers: RagCliHandlers) -> dict[str, Any]:
    run_indexing_worker(handlers.indexing_worker())
    return {"is_stopped": True}


def _metadata(pairs: Sequence[str]) -> dict[str, str]:
    metadata: dict[str, str] = {}
    for pair in pairs:
        name, separator, value = pair.partition("=")
        if not separator:
            raise FilterInvalidError(field="metadata", reason="must be written NAME=VALUE")
        metadata[name.strip()] = value.strip()
    return metadata


def _write_json(stream: TextIO, body: Mapping[str, object]) -> None:
    stream.write(json.dumps(body, ensure_ascii=False) + "\n")
