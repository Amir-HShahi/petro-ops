# Phase 9 tasks

## Order

1. Amir: A1 (today).
2. In parallel:
   - Ali: L0 → L1 → L2 → L3 → L4 → L5
   - Amirhosein: H0 → H1 → H2 → H3 → H4 → H5
   - Amir: A2
3. Amir: A3, after Ali's and Amirhosein's PRs are merged.
4. Amir: A4.

## Ali

### L0. Decisions (first, Amirhosein's H1 waits on it)
- [ ] L0.1 Agree with the team where the IKE code lives (proposed: new `ike` context) and limit links to one Node.
- [ ] L0.2 Write ADR 0020.
- [ ] L0.3 Update OQ 1, OQ 5 and AOQ 4 in `domain-model.md` and `application-services.md`.

### L1. Create the `executor` context
- [ ] L1.1 Run the `new-bounded-context` skill for `executor`.
- [ ] L1.2 Hand the `ExecutorReader` Protocol, the `ExecutorView` DTO and its fake to Amirhosein (day one).

### L2. Domain model
- [ ] L2.1 Aggregate `Executor` with id, owner Node, `ExecutorKind`, organizational role and availability.
- [ ] L2.2 Entity `ExpertiseArea` with technical tags and required evidence (`ExpertiseEvidence`).
- [ ] L2.3 Entity `ProjectParticipation`.
- [ ] L2.4 Domain errors and the `ExecutorRegistered` event.
- [ ] L2.5 Unit tests for the invariants.

### L3. Executor management use cases
- [ ] L3.1 `RegisterExecutor`: check that the Node and the evidence exist.
- [ ] L3.2 `AddExpertise` and `AddProjectParticipation`.
- [ ] L3.3 Queries `get_executor` and `list_executors_by_node`.
- [ ] L3.4 Postgres `ExecutorRepository` and migration `0012`.
- [ ] L3.5 Integration test for the repository.

### L4. Executor matching
- [ ] L4.1 Domain service `ExecutorMatcher`: score from tag overlap, embedding similarity and history with similar Issues.
- [ ] L4.2 Use case `ProposeExecutors`: Top-K candidates with an explanation that cites evidence, no assignment. Event: `ExecutorCandidatesProposed`.
- [ ] L4.3 Ports `IssueReader` and `Embedder`.
- [ ] L4.4 Unit tests for the matcher: no candidates, tied scores, confidentiality.

### L5. Interfaces
- [ ] L5.1 API: `POST /executors`, `GET /executors/{id}`, `GET /nodes/{id}/executors`, `POST /issues/{id}/executor-candidates`.
- [ ] L5.2 CLI: `offline-rag executor register|show|list|propose`.
- [ ] L5.3 Sample Executor fixtures.
- [ ] L5.4 Executors tab on the pipeline page (optional).
- [ ] L5.5 ADR 0021 and the `EXECUTOR_*` section in `errors.md`.

## Amir

### A1. Hand over the rest of phase 8 (today)
- [ ] A1.1 Create `feat/rag-eval` from `master`, commit the uncommitted wave 4 work as is, and push it for Amirhosein.

### A2. Relationship summary (use a fake `IKEGraphReader` until H5.2 is merged)
- [ ] A2.1 Use case `SummarizeIKEGraph` (input `node_id`, output a summary with citations).
- [ ] A2.2 Prompt `prompts/ike_summary/v1.md`, registered in `registry.yaml`.
- [ ] A2.3 Port `IKESummaryGenerator` with an Ollama adapter and a fake.
- [ ] A2.4 Leave out links above the Node's confidentiality level.
- [ ] A2.5 Unit tests, integration test and ADR 0023.

### A3. Phase 9 wiring (after Ali's and Amirhosein's PRs are merged)
- [ ] A3.1 Add `build_executor` and `build_ike` to `bootstrap.py`.
- [ ] A3.2 Mount the routers and register the CLI commands.
- [ ] A3.3 Add new variables to `settings.py`, `.env.example` and `test_settings.py`.
- [ ] A3.4 Smoke test: register Executor, propose Executors, link knowledge, build summary.

### A4. Eval
- [ ] A4.1 Regression test on `executor_matching.jsonl` (target: Top-3 ≥ 80%, citations 100%).
- [ ] A4.2 Record the numbers in `evaluation-baseline.md`.
- [ ] A4.3 Final review of all three branches.

## Amirhosein

### H0. Finish phase 8 on `feat/rag-eval`
- [ ] H0.1 Make the wave 4 work pass the gate: embedding duplicate flags, wiring, and the smoke, regression and e2e tests.
- [ ] H0.2 Run the eval on `qa.jsonl` (Recall@5, faithfulness, unanswerable accuracy), with the reranker off and on.
- [ ] H0.3 Set `RERANKER_IS_ENABLED` and tune `EMBEDDING_*_SIMILARITY` and `CHUNK_MAX_TOKENS`.
- [ ] H0.4 Fill in "Eval results" in ADRs 0014 to 0017, and write ADRs 0018 (embedding duplicate thresholds) and 0019 (real token counts).
- [ ] H0.5 Update `running-ingestion.md`, `evaluation-baseline.md`, `domain-model.md` and `application-services.md`.
- [ ] H0.6 Review (`ddd-reviewer`, `/code-review high`), fix findings and open the PR.

### H1. Create the `ike` context (after Ali's L0)
- [ ] H1.1 Run the `new-bounded-context` skill for `ike`.
- [ ] H1.2 Use the fake `ExecutorReader` until Ali's code is merged.

### H2. Relationship domain model
- [ ] H2.1 Value object `RelationType` with the 12 relation types of spec §13.1.
- [ ] H2.2 Entity `IKELink`: two ends, relation type, score or evidence, and time.
- [ ] H2.3 Aggregate `IKEGraph` (one per Node) with these invariants:
  - Each relation type allows only its own end kinds.
  - No duplicate links.
  - No cycles in blocked-by and decomposes-into.
  - Supports and limits stay apart.
  - Both ends belong to the same Node.
- [ ] H2.4 Events `KnowledgeLinkedToIssue` and `ExecutorAssigned`.
- [ ] H2.5 Unit tests for the invariants.

### H3. Issue–knowledge comparison
- [ ] H3.1 Use case `LinkKnowledgeToIssue`.
- [ ] H3.2 Use case `SuggestKnowledgeForIssue`: compare the Issue with the RAG index. If no candidate is above the threshold, suggest `ISSUE_LACKS_KNOWLEDGE`.
- [ ] H3.3 Ports `IssueReader`, `KnowledgeReader` and `KnowledgeRetriever`.

### H4. Executor assignment
- [ ] H4.1 Use case `AssignExecutor`: check that the Executor belongs to the same Node.
- [ ] H4.2 React to `IssueDecomposed` to suggest knowledge links (optional).

### H5. Storage and interfaces
- [ ] H5.1 Postgres `IKEGraphRepository` and migration `0013`.
- [ ] H5.2 Query `IKEGraphReader`: an Issue's links, Issues without knowledge, Executors of a topic.
- [ ] H5.3 API: `POST /issues/{id}/knowledge-links`, `GET /issues/{id}/knowledge-suggestions`, `POST /issues/{id}/executors`, `GET /nodes/{id}/ike-graph`.
- [ ] H5.4 CLI: `offline-rag ike link|suggest|assign|show`.
- [ ] H5.5 Relationship table on the pipeline page (optional).
- [ ] H5.6 Integration test, ADR 0022 and the `IKE_*` section in `errors.md`.
