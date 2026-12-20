# Errors

This is the error contract for the Python core, the Spring Boot backend and the Next.js frontend. All three follow it.

## Codes

- Every error has a code in `CONTEXT_REASON` form, upper snake case, for example `KNOWLEDGE_DUPLICATE`.
- `CONTEXT` is the bounded context. `REASON` says what went wrong.
- Codes are unique across the project. Once released, a code is never renamed or reused.
- Clients decide what to do based on the code, never on the message text.

## Categories

Each error belongs to one category. The category decides the HTTP status.

| Category | Meaning | HTTP status |
|---|---|---|
| Domain | A business rule was broken by the request | 400, 409 or 422 |
| Not found | The requested item doesn't exist | 404 |
| Infrastructure | A model, database, file or other dependency failed | 503 |
| Unexpected | Anything not covered above, which is a bug | 500 |

New categories need an ADR.

## Response format

APIs return errors as [RFC 9457 Problem Details](https://www.rfc-editor.org/rfc/rfc9457), with `Content-Type: application/problem+json`.

```json
{
  "type": "KNOWLEDGE_DUPLICATE",
  "title": "Duplicate knowledge item",
  "status": 409,
  "detail": "KnowledgeItem 'a17' duplicates 'b42' in node 'N7'.",
  "request_id": "3f9c1e2a",
  "details": { "item_id": "a17", "duplicate_of": "b42", "node_id": "N7" }
}
```

- `type` is the error code.
- `detail` is the message saying what is wrong. The frontend shows it as is.
- `details` holds structured values. Its fields are part of the contract for that code.
- Responses never contain stack traces, file paths or internal library errors.

## Request ID

- The frontend creates a request ID for each user action and sends it as the `X-Request-ID` header.
- The backend forwards the same header to the core. If a request arrives without one, the first service creates it.
- Every service puts the request ID in its logs and in error responses.
- The frontend may show it to users as an error reference, so a report can be traced through all three services.

## Frontend

- The frontend shows the code and the message it receives. It doesn't map codes to its own text.

## Catalog

Add a row in the same PR that adds the code.

| Code | Category | Meaning | How to fix |
|---|---|---|---|
| `ORGANIZATION_INVALID_NODE_IDENTIFIER` | Domain | A Node id is empty or starts or ends with a space. | Send the Node id exactly as it is in the registry. |
| `ORGANIZATION_INVALID_LAYER_INDEX` | Domain | A Layer index is not a whole number from 0 to 4. | Use a Layer from 0 (strategic) to 4 (knowledge sources). |
| `ORGANIZATION_INVALID_LAYER_DETAIL_LEVEL` | Domain | Layer 4 was given a detail level, or Layers 0 to 3 were given none. | Leave the detail level empty for Layer 4 and set one for every other Layer. |
| `ORGANIZATION_PARENT_NODE_REQUIRED` | Domain | A Node below Layer 0 has no parent Node. | Give the parent Node it reports to. |
| `ORGANIZATION_TOP_LAYER_NODE_HAS_PARENT` | Domain | A Layer 0 Node was given a parent, but Layer 0 is the top. | Remove the parent, or put the Node in a lower Layer. |
| `ORGANIZATION_PARENT_NOT_IN_HIGHER_LAYER` | Domain | A parent Node is in the same Layer as its child or a lower one. | Pick a parent in a higher Layer (a lower number). |
| `ORGANIZATION_PARENT_STRUCTURE_NOT_TRACKED` | Domain | A Node was placed under a parent whose internal structure is not tracked, so it cannot have children. | Turn on tracking for the parent, or pick another parent. |
| `ORGANIZATION_NODE_NOT_FOUND` | Not found | No Node has the requested id, for example the parent given for a new Node. | Check the id, or register that Node first. |
| `ORGANIZATION_LAYER_NOT_FOUND` | Not found | A Layer is missing from the database, so the five Layers were not loaded. | Run `uv run alembic upgrade head`. |
| `ORGANIZATION_NODE_ALREADY_REGISTERED` | Domain | A Node with the same id is already registered. | Pick another id. |
| `ORGANIZATION_TOP_LAYER_NODE_ALREADY_REGISTERED` | Domain | A second Node was sent to Layer 0, which holds one Node at the top. | Register the Node in a lower Layer under an existing Node. |
| `ORGANIZATION_STORAGE_FAILED` | Infrastructure | The local database of Nodes and Layers cannot be read or written, or a new Node's id is already taken. | Check that Postgres is running and the migrations have run, then try again. |
| `ORGANIZATION_NODE_REGISTRY_FILE_NOT_READABLE` | Not found | The Node registry CSV to import does not exist or cannot be read. | Check the path given to `organization import-nodes --file`, or `NODE_REGISTRY_PATH`. |
| `ORGANIZATION_NODE_REGISTRY_FILE_INVALID` | Domain | A row of the Node registry CSV is missing a column or has a value it cannot hold. `details` names the row and column. | Fix that row as described in `fixtures/registry/README.md`. |
| `ORGANIZATION_LAYER_RECEIVES_NO_PACKAGE` | Domain | Transfer rules were defined for Layer 4, which only provides knowledge. | Define transfer rules for Layers 0 to 3 only. |
| `ORGANIZATION_TRANSFER_TOPIC_REQUIRED_AND_EXCLUDED` | Domain | A topic is both required and excluded in a Layer's transfer rules. `details.topics` lists them. | Keep each topic in one list only. |
| `ORGANIZATION_TRANSFER_RULE_FIELD_EMPTY` | Domain | A topic, the output format or the source reference level of a transfer rule is blank. `details.field` names it. | Fill in that field. |
| `ORGANIZATION_INVALID_PACKAGE_LENGTH` | Domain | The maximum TransferPackage length is not a whole number of tokens above 0. | Give a positive number of tokens. |
| `ISSUE_FIELD_EMPTY` | Domain | The id, title or description of an Issue or a SubIssue is blank. `details.field` names it. | Fill in that field. |
| `ISSUE_SUB_ISSUE_ID_TAKEN` | Domain | A SubIssue id is already used by its Issue or by another SubIssue of the same Issue. | Give the SubIssue another id. |
| `ISSUE_SUB_ISSUE_PARENT_NOT_FOUND` | Domain | A SubIssue's parent is neither its Issue nor one of that Issue's SubIssues. | Split the Issue itself or one of its existing SubIssues. |
| `ISSUE_SUB_ISSUE_CYCLE` | Domain | Stored SubIssues are each other's parents, so they do not form a tree. `details.sub_issue_ids` lists them. | Fix the parents of those SubIssues so each one leads up to the Issue. |
| `ISSUE_INVALID_SUB_ISSUE_POSITION` | Domain | The SubIssues under one parent are not numbered 1, 2, 3 and on. | Renumber the SubIssues under that parent without gaps. |
| `ISSUE_INVALID_SIMILAR_ISSUE_FLAG` | Domain | A stored similar-Issue flag points at its own Issue, or the same Issue is flagged twice. | Remove the extra flag from `similar_issue_flag`. |
| `ISSUE_INVALID_SUB_ISSUE_CANDIDATE` | Domain | Stored SubIssue candidates share a number, have a number below 1, or an accepted one names a SubIssue the Issue does not have. | Fix the rows of that Issue in `sub_issue_candidate`. |
| `ISSUE_SUB_ISSUE_CANDIDATE_NOT_FOUND` | Not found | An Issue has no SubIssue candidate with the number given. | Check the numbers with `issue show`, or run `issue decompose` for new candidates. |
| `ISSUE_SUB_ISSUE_CANDIDATE_ALREADY_ACCEPTED` | Domain | A SubIssue candidate was accepted before, so it is a SubIssue already. `details.sub_issue_id` names it. | Leave that number out. |
| `ISSUE_KNOWLEDGE_REQUIRED` | Domain | An Issue was sent for decomposition without any KnowledgeItem, so no suggestion could cite a source. | Name at least one item with `--knowledge-item`. |
| `ISSUE_KNOWLEDGE_ITEM_NOT_FOUND` | Not found | A KnowledgeItem named for a decomposition does not exist. | Use the item id that `knowledge submit` printed. |
| `ISSUE_KNOWLEDGE_TOO_LARGE` | Domain | The named KnowledgeItems do not fit in the model's context next to the prompt. `details` gives both sizes in tokens. | Name fewer or shorter items. |
| `ISSUE_KNOWLEDGE_UNAVAILABLE` | Infrastructure | The chunks of the named KnowledgeItems cannot be read. | Check that Postgres is running and `DATABASE_URL` points to it. |
| `ISSUE_MODEL_URL_NOT_LOCAL` | Infrastructure | `OLLAMA_URL` is not a loopback address, which the offline rule forbids. | Set `OLLAMA_URL` to an address on this machine, such as `http://127.0.0.1:11434`. |
| `ISSUE_MODEL_UNAVAILABLE` | Infrastructure | The local LLM did not answer a decomposition: Ollama is not running, the model is not pulled, or it timed out. | Start Ollama, pull the model in `models/manifest.yaml`, then try again. |
| `ISSUE_MODEL_REGISTRY_UNAVAILABLE` | Infrastructure | The `issue_decomposition` prompt or its model is missing from `prompts/registry.yaml` or `models/manifest.yaml`. | Restore the registry entries and the prompt file. |
| `ISSUE_DECOMPOSITION_ANSWER_INVALID` | Infrastructure | The LLM's answers to a decomposition were not the JSON the prompt asks for, on every attempt. | Try again, or name other KnowledgeItems. |
| `ISSUE_SUB_ISSUE_NOT_FOUND` | Not found | An Issue has no SubIssue with the id given, or a stored SubIssue waits for one that is not there. | Check the ids with `issue show`. |
| `ISSUE_SUB_ISSUE_POSITION_OUT_OF_RANGE` | Domain | A SubIssue was moved to a place its siblings do not have. `details.sibling_count` gives the number of places. | Give a place from 1 to the number of siblings. |
| `ISSUE_SUB_ISSUE_DEPENDENCY_CYCLE` | Domain | SubIssues would wait for each other, directly or through others. `details.sub_issue_ids` lists them. | Remove one of the dependencies first, or leave this one out. |
| `ISSUE_SUB_ISSUE_DEPENDENCY_NOT_FOUND` | Not found | A SubIssue does not wait for the SubIssue named. | Check its `depends_on` with `issue show`. |
| `ISSUE_ARCHIVED_IS_FINAL` | Domain | An archived Issue or SubIssue was given another status. | Raise a new Issue, or add a new SubIssue, instead. |
| `ISSUE_RESOLVE_REQUIRED` | Domain | An Issue was set to resolved with `change-status`. | Use `issue resolve` with a resolution summary. |
| `ISSUE_HAS_OPEN_SUB_ISSUES` | Domain | An Issue was resolved while some SubIssues are still open. `details.sub_issue_ids` lists them. | Set each of them to resolved, unresolved or archived first. |
| `ISSUE_CLOSED` | Domain | A resolved or archived Issue was changed: its SubIssues, candidates, dependencies or priority. | Change the Issue's status first to reopen it. |
| `ISSUE_NOT_FOUND` | Not found | No Issue has the requested id. | Check the id that `issue raise` printed, or list the Node's Issues with `issue list`. |
| `ISSUE_OWNER_NODE_NOT_FOUND` | Not found | An Issue was raised for a Node that is not registered in Organizational Hierarchy. | Register the Node first, for example with `uv run organization import-nodes`. |
| `ISSUE_STORAGE_FAILED` | Infrastructure | The local database of Issues cannot be read or written, or two SubIssues were added under the same parent at the same moment. | Check that Postgres is running and the migrations have run, then try again. |
| `ISSUE_NODE_REGISTRY_UNAVAILABLE` | Infrastructure | The registered Nodes of Organizational Hierarchy cannot be read, so the owner of a new Issue cannot be checked. | Check that Postgres is running and `DATABASE_URL` points to it. |
| `EVALUATION_INVALID_JUDGE_THRESHOLD` | Domain | A judge threshold is not a whole number of points from 1 to 20. | Give a score from 1 to 20, such as 18. |
| `KNOWLEDGE_EMPTY_FILE` | Domain | A submitted file has no content. | Submit the file again with its content. |
| `KNOWLEDGE_UNSUPPORTED_FORMAT` | Domain | A submitted file is not DOC, DOCX or PDF. The format is read from the file content, not its name. | Convert the file to DOC, DOCX or PDF. |
| `KNOWLEDGE_INVALID_VERSION_HISTORY` | Unexpected | A KnowledgeItem was built with versions that break the version rules. This is a bug or corrupted storage. | Report it with the `request_id`. |
| `KNOWLEDGE_FILE_TOO_LARGE` | Domain | A submitted file is larger than `MAX_FILE_MB`. | Split the file or compress its images, then submit it again. |
| `KNOWLEDGE_REQUEST_INVALID` | Domain | An API request is missing a field or has a field of the wrong type. `details.problems` lists each field and what is wrong with it. | Fix the listed fields and send the request again. |
| `KNOWLEDGE_OWNER_NODE_NOT_FOUND` | Not found | Knowledge was submitted for a Node that is not registered. | Register the Node first, or use the id of a registered Node. |
| `KNOWLEDGE_ITEM_NOT_FOUND` | Not found | No KnowledgeItem has the requested id. | Check the id. |
| `KNOWLEDGE_SOURCE_FILE_NOT_READABLE` | Not found | The file named in the command does not exist or cannot be read. | Check the path and the file's permissions. |
| `KNOWLEDGE_STORAGE_FAILED` | Infrastructure | The local knowledge database cannot be read or written, or a new item's id is already taken. | Check that `DATA_DIR` is writable and has free space, then try again. |
| `KNOWLEDGE_SOURCE_FILE_STORAGE_FAILED` | Infrastructure | A submitted file cannot be written to the local file store. | Check that `DATA_DIR` is writable and has free space, then try again. |
| `KNOWLEDGE_NODE_REGISTRY_UNAVAILABLE` | Infrastructure | The registered Nodes of Organizational Hierarchy cannot be read from Postgres. | Check that Postgres is running and `DATABASE_URL` points to it. |
| `KNOWLEDGE_VERSION_NOT_FOUND` | Not found | A KnowledgeItem has no version with the requested tag. | Check the version tag, such as `v1`. |
| `KNOWLEDGE_VERSION_CHANGE_REASON_MISSING` | Domain | A new version was published without a change reason. Every update must say why it was made (spec §7.6). | Send a short `change_reason`, then publish again. |
| `KNOWLEDGE_VERSION_UNCHANGED` | Domain | The file published as a new version is byte for byte the item's active version, so nothing changed. | Publish the changed file, or keep the active version. |
| `KNOWLEDGE_EXTRACTED_CONTENT_NOT_FOUND` | Not found | Nothing has been extracted from the requested version yet, or its extraction failed. | Run the extraction for that version. |
| `KNOWLEDGE_EXTRACTION_FAILED` | Domain | A file could not be read as the format its content claims. It may be damaged, password protected or another file type. | Open and save the file again, then submit it again. |
| `KNOWLEDGE_DOC_CONVERTER_UNAVAILABLE` | Infrastructure | A DOC file needs LibreOffice to be converted, and it is missing or did not finish in time. | Install LibreOffice or set `LIBREOFFICE_PATH`, then run the extraction again. |
| `KNOWLEDGE_PARSER_MODELS_UNAVAILABLE` | Infrastructure | Docling's layout or table-structure models are not in `DOCLING_MODELS_DIR`, so a PDF cannot be read. | Download them with `docling-tools models download layout tableformer -o <DOCLING_MODELS_DIR>`, then run the ingestion again. |
| `KNOWLEDGE_INVALID_EXTRACTED_CONTENT` | Unexpected | A parser returned content that breaks the extraction rules. This is a bug in a parser. | Report it with the `request_id`. |
| `KNOWLEDGE_MODEL_UNAVAILABLE` | Infrastructure | A local model did not answer: Ollama is not running, the model is not pulled, or the request timed out. | Start Ollama, pull the model in `models/manifest.yaml`, then run the step again. |
| `KNOWLEDGE_MODEL_OUTPUT_INVALID` | Infrastructure | A local model kept answering in a shape its output schema does not allow. | Try again. If it keeps failing, report it with the `request_id`. |
| `KNOWLEDGE_MODEL_URL_NOT_LOCAL` | Infrastructure | `OLLAMA_URL` points off this machine, which the offline rule forbids. | Set `OLLAMA_URL` to a loopback address such as `http://127.0.0.1:11434`. |
| `KNOWLEDGE_MODEL_REGISTRY_UNAVAILABLE` | Infrastructure | The prompt or model of a task cannot be loaded from `prompts/registry.yaml` or `models/manifest.yaml`. | Check both files, and that the core runs from the repository root or `PROMPTS_DIR` and `MODEL_MANIFEST_PATH` are set. |
| `KNOWLEDGE_INGESTION_NOT_FOUND` | Not found | No ingestion has the requested id. | Check the id returned when the file was submitted. |
| `KNOWLEDGE_INGESTION_ALREADY_RUNNING` | Domain | A version was sent for ingestion again while an earlier run has not ended. | Wait until the earlier run is `completed` or `failed`, then try again. |
| `KNOWLEDGE_INGESTION_STATUS_CHANGED` | Domain | Two workers tried to start the same ingestion step at once; the second one stopped and changed nothing. Workers handle it themselves. | Nothing; the first worker carries on. |
| `KNOWLEDGE_INGESTION_INVALID_TRANSITION` | Unexpected | An ingestion was asked to move to a status its current status does not allow. This is a bug. | Report it with the `request_id`. |
| `KNOWLEDGE_MESSAGE_BROKER_UNAVAILABLE` | Infrastructure | The local RabbitMQ broker cannot be reached or did not confirm a message. The message stays in the outbox and is sent later. | Start RabbitMQ and check `RABBITMQ_URL`. |
| `KNOWLEDGE_QUEUE_MONITOR_UNAVAILABLE` | Infrastructure | The queue counts cannot be read from RabbitMQ's management API: the broker is down, runs without the management plugin, or refuses the user in `RABBITMQ_MANAGEMENT_URL`. Ingestion itself is not affected. | Start RabbitMQ from `docker/docker-compose.yml` and check `RABBITMQ_MANAGEMENT_URL`. |
| `RAG_QUESTION_EMPTY` | Domain | A question for a grounded answer is blank. | Type a question and ask again. |
| `RAG_FILTER_INVALID` | Domain | A retrieval filter cannot be applied, such as a date that is not a date or a `from_date` after the `to_date`. `details.field` names it. | Fix that filter and ask again. |
| `RAG_NODE_NOT_FOUND` | Not found | A question was asked for a Node that is not registered in Organizational Hierarchy. | Check the id, or register the Node first, for example with `uv run organization import-nodes`. |
| `RAG_EMBEDDING_UNAVAILABLE` | Infrastructure | The local embedding model did not answer: Ollama is not running, the model is not pulled, or it timed out. | Start Ollama, pull the embedding model in `models/manifest.yaml`, then try again. |
| `RAG_VECTOR_INDEX_UNAVAILABLE` | Infrastructure | The chunk index in Postgres cannot be read or written: Postgres is down, pgvector is missing or the migrations have not run. | Start Postgres from `docker/docker-compose.yml` and run `uv run alembic upgrade head`. |
| `RAG_LLM_UNAVAILABLE` | Infrastructure | The local LLM did not answer a question: Ollama is not running, the model is not pulled, or it timed out. | Start Ollama, pull the model in `models/manifest.yaml`, then try again. |
| `RAG_ANSWER_MALFORMED` | Infrastructure | The LLM's answers were not the JSON the `question_answering` prompt asks for, on every attempt. `details.attempt_count` gives the number of attempts. | Try again, or ask the question in another way. |
| `RAG_MODEL_URL_NOT_LOCAL` | Infrastructure | `OLLAMA_URL` points off this machine, which the offline rule forbids. `details.host` names it. | Set `OLLAMA_URL` to a loopback address such as `http://127.0.0.1:11434`. |
| `RAG_MODEL_REGISTRY_UNAVAILABLE` | Infrastructure | The prompt or model of a RAG task cannot be loaded from `prompts/registry.yaml` or `models/manifest.yaml`. `details.task` names the task or model role. | Check both files, and that the core runs from the repository root or `PROMPTS_DIR` and `MODEL_MANIFEST_PATH` are set. |
| `RAG_RERANKER_UNAVAILABLE` | Infrastructure | The cross-encoder reranker cannot be loaded from `RERANKER_MODEL_DIR` or failed while scoring. | Download the weights with the command in `models/manifest.yaml`, or set `RERANKER_IS_ENABLED=false`. |
| `RAG_KNOWLEDGE_UNAVAILABLE` | Infrastructure | The chunks or item metadata of Knowledge Management cannot be read, so a KnowledgeItem version cannot be indexed. | Check that Postgres is running and `DATABASE_URL` points to it. The indexing message is retried. |
| `RAG_NODE_REGISTRY_UNAVAILABLE` | Infrastructure | The registered Nodes of Organizational Hierarchy cannot be read, so the retrieval scope of a Node cannot be built. | Check that Postgres is running and `DATABASE_URL` points to it. |
| `UNEXPECTED_ERROR` | Unexpected | A failure that is not a project error reached the edge. This is a bug. | Report it with the `request_id`. |
