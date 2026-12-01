# Application API

The service exposes model, learning, source, connection and conversational resources under `/api/v1` within AWM-ADM 0.5.0. See [local workspace access](LOCAL_ACCESS.md), [connection and usage](CONNECTION.md), [conversations](CONVERSATIONS.md) and [OpenAPI](../contracts/openapi.json).

Native integrations in separate containers can use an explicitly configured [trusted Docker client network](TRUSTED_CLIENTS.md), for example `http://awm-adm:9527/api/v1`. The same routes, workspace authority and revision/idempotency contracts apply; no alternate endpoint or authentication bypass is needed. Default installations reject this address until both the Host and private peer network are configured.

The public API runs at `http://127.0.0.1:9527/api/v1`. It exposes independent ADM initialization, durable local requests, exact result bindings, owner settings/requirements, bounded model operations and retained events. The [browser console](CONSOLE.md) uses these same routes for owner workflows. [Bounded learning and provider dispatch](LEARNING.md) use separate owner-authorized resources. A gap alone does not create a provider grant: an explicit episode can attach eligible requests, retain their learning interests, and trigger a new local attempt after checked publication. Provider output is never substituted for a request result.

The request union includes `recall_evidence`: 1–32 exact entity/predicate selectors, `limit` up to 100 and a context-bound cursor, returning attributed accepted records across their recorded scopes. It adds no endpoint or model mutation. See [evidence recall](EVIDENCE_RECALL.md) and its [schema](../contracts/schemas/RecallQuery.schema.json).

## Direct interaction resources

Historical structured queries support `lookup_fact` with `effective_at`, and `lookup_fact_period` with inclusive `effective_from` and exclusive `effective_to`. Both use canonical UTC instants, an `entity_id` and a `predicate`. Automatic Ask preserves calendar-date precision using the captured system timezone unless the user specifies one. See [temporal semantics](TEMPORAL_INTERPRETATION.md) and [sources](SOURCES.md) for full-period support requirements. Existing instant queries and stored artifact profiles are unchanged.

All paths below are relative to `/api/v1` and use the shared local workspace boundary.

| Resource | Purpose |
| --- | --- |
| `GET /connection` | Saved configuration and enabled/testing/disabled state, without its secret |
| `POST /connection/enable`, `/connection/disable` | Idempotent test-and-enable, or disable retaining the key |
| `GET /connection/operations/{id}`, `/connection/usage` | Activation progress and known/unknown call usage |
| `POST /adms/{adm}/ask`, `/teach` | Direct input: `text`, optional `attachments`, `reply_to` and `idempotency_key` |
| `GET /adms/{adm}/chat/{ask|teach}` | Stable channel history: default forward `after`; backward `direction=backward` with optional exclusive `before`; limit 1–100, chronological items with `sequence`, `next_cursor`, `has_more` |
| `GET /adms/{adm}/interactions/{id}` | Readable progress, local outcome and explanation |
| `POST /adms/{adm}/interactions/{id}/cancel` | Stop active work; preserve accepted knowledge and completed outcomes |
| `GET /adms/{adm}/activity` | Time/type/origin-filtered console/API history |
| `GET /adms/{adm}/knowledge` | Current accepted declaration/evidence search, revision-bound pages |
| `POST /adms/{adm}/source-queues` | Explicit managed source-only intake using direct-message input |
| `/adms/{adm}/conversations` | Retained exchange internals and legacy history reads |
| `/adms/{adm}/interpretation-sessions`, `/interpretations` | Explicit preview, clarification and confirmation APIs |
| `/adms/{adm}/attachments`, `/intake` | Immutable upload, selected originals and bounded producer routes |

For example, send `{"text":"Can one more item be borrowed when one is already borrowed and one is available?","idempotency_key":"question-1"}` to the model's Ask endpoint. Read the returned interaction until its outcome is ready. Teach accepts the same shape and automatically checks and publishes clear requests; `reply_to` associates a clarification with its original exchange. Ask cannot silently teach. Teach replies preserve bounded unfinished-task inputs even after a clarification was answered; completed or cancelled work is not replayed. Preparation failures can include additive `failure_diagnostics` with bounded `stage`, `code`, `message` and field-path `issues`. `failed` / `invalid_preparation` is not a request for user clarification; no automatic preparation retry follows it.

For a generated field length/count violation, an issue also includes `actual_length`, the applicable `max_length` or `min_length`, and `unit` (`characters` or `items`). For example, `string_too_long` at `plan.children[0].objective` can report `actual_length: 2403`, `max_length: 2000`, `unit: characters`. These are measured counts and local bounds, not copies of provider text. The readable diagnostic includes the counts; task, interaction and plugin reads retain the same packet without initiating work. Older records lacking these fields are not retrospectively enriched or retried.

`GET /adms/{adm}/history-options` retains revision-bound historical lookup metadata. Existing structured requests, requirements, snapshots, sources, feeds, proofs and diagnostic APIs remain available. Manual chat setup/decisions/renewal, separate connection-test/global-enable controls and financial mutation routes are retired. Historical price/allowance reads remain for retained accounting, not permission to issue new work.

Successful historical Ask outcomes include additive `value_metadata` with `unit` (exact checked string or null when unavailable) and `query_scope` (a point with `effective_at`, or an interval with inclusive `effective_from` and exclusive `effective_to`). Compact/fallback answers and narration use the same bound metadata. Null or absent legacy metadata does not mean unitless. Unsuccessful/unknown answers do not gain successful-value metadata. This presentation projection does not change the authoritative result, query/result digests or stored model/snapshot profiles; see [Ask](ASK.md).

URL versioning remains `/api/v1` with no v2/v3 aliases; owned operational schema is 20. Core encodings remain compatible. Snapshots containing typed temporal evidence use the [required-feature service envelope](TEMPORAL_EVIDENCE.md); legacy-only snapshots retain their existing transport. Public health paths remain `/health/live` and `/health/ready`. See [Connection](CONNECTION.md), [Conversations](CONVERSATIONS.md) and [History](HISTORY.md).

## Open the local workspace

Fresh stores open without setup; ordinary updates preserve compatible runtime data and historical actor references.

The standard-library example client needs no login or API key:

```sh
python3 scripts/api_client.py /api/v1/adms
python3 scripts/api_client.py /api/v1/openapi.json > openapi.json
```

All retained public operations use the shared local HTTP boundary. Same-origin console and native local requests are accepted without user credentials. Foreign/null origins, cross-site requests, browser form mutations and off-host peers are rejected. Provider secrets remain masked; internal machine credentials remain private. See [Local workspace access](LOCAL_ACCESS.md). The `/auth/*` setup/login/session/password/recovery/token routes are retired.

`GET /system` includes `request_limits` and `local_service`: profile `awm-adm-local/1`, stable `installation_id`, `connection_ready` and a safe `reason`. Readiness makes no provider call. The plugin checks this contract before using its small operation subset; it does not expose every public route.

## Installation settings

`GET /settings` reads current values, startup defaults and a revision. `PUT /settings` atomically saves `{expected_revision, values}` for shared provider-call limits and `catalog_predicate_limit`. Saves affect new work without restart or provider calls; stale conflicting edits return `settings_conflict`. See [Service settings](SETTINGS.md) for exact fields and preservation rules.

## Instances and model operations

Create `create.json`:

```json
{"idempotency_key":"my-first-adm","name":"My first ADM","mode":"backward"}
```

```sh
python3 scripts/api_client.py /api/v1/adms --method POST --body create.json
python3 scripts/api_client.py /api/v1/operations/OPERATION_UUID
```

Creation returns `202` and an operation resource. Poll until `succeeded` or `failed`. A successful operation identifies the new ADM; an empty ADM has no domain declarations. HTTP disconnect does not cancel creation or lose its durable identity.

Failed creations retain safe diagnostics, including `resource_exhausted` with `details.reason=model_limit_reached` when capacity is full. An operation's `retry_new_creation` is true only for a terminal failed creation with no allocated model and no unresolved legacy orphan reservation. It permits an explicitly requested new attempt after addressing the cause; it does not enqueue one. Reusing the old idempotency key always returns the old operation. Allocated or uncertain operations must be reconciled first. Historical generic errors remain generic rather than acquiring an invented cause.

| Route, relative to `/api/v1` | Contract |
| --- | --- |
| `GET /adms` | List workspace models, bounded by the configured instance count; trusted local clients share workspace access. |
| `POST /adms` | Owner-only idempotent operation. Body has key, name, mode and optional `snapshot`. |
| `GET /operations` | Owner-only latest 50 metadata summaries, without snapshot bodies. |
| `GET /operations/{id}` | Owner operation status, resulting ADM identity or snapshot, and safe failure. |
| `GET /adms/{adm}` | Identity, mode, owner epoch, current revision and theory/support/policy identities, archived state. |
| `GET /adms/{adm}/capabilities` | Bounded local catalog computation; remote providers are unnecessary. |
| `GET /adms/{adm}/model[?revision=UUID]` | Scoped read of one immutable revision, its context, declarations and recorded artifact values. Does not rerun admission or assign proof status. |
| `GET /adms/{adm}/versions[?after=N&limit=N&order=asc]` | Immutable model/policy revision metadata; detail at `/versions/{revision}`. |
| `GET/PUT /adms/{adm}/requirements` | Inspect or locally check and install the owner policy. PUT requires `expected_epoch`. |
| `PATCH /adms/{adm}/settings` | Owner `{expected_epoch, mode}`; forward/backward changes affect future decisions. |
| `POST /adms/{adm}/archive` | Owner `{expected_epoch}`; fence active requests and reject new work; preserve data. |
| `POST /adms/{adm}/snapshot-exports` | Owner idempotent export operation pinned to the accepted revision at receipt. |

A snapshot transport is `{manifest: BASE64, files: {ARTIFACT_PATH: BASE64}}`, carrying exact core snapshot bytes. Exports return this object under `result.snapshot`; place it in a create/import body to clone independently. A public JSON body is limited to **2 MiB**, including base64. Exports are checked and limited so their package fits this import envelope with bounded metadata. Larger models use the streamed snapshot-transfer routes described below; this legacy JSON path retains its small-response contract.

Imports recheck finite content, evidence closure, typed state and the actual owner policy. They do not import proof status or operational authority. Exports preserve the source ADM identity as provenance and exclude requests, credentials, attempts, consumers and jobs. Neither operation is an operational backup.

Creation and model-operation idempotency keys are installation-scoped. Request keys are ADM-scoped. Identical validated canonical input returns the same resource; changed input under the same key returns `409`. The shared local HTTP boundary is checked on every replay. Failed operations keep their identity; an explicit new key is needed for a new operation. A committed instance can be reconciled with its operation after restart without creating a duplicate. A failed validation never produces a ready instance.

## Teaching readiness metadata

Ordinary Teach interaction reads may include `preparation_assessment`, described in [preparation readiness](PREPARATION_READINESS.md). A `missing_information` assessment yields `needs_input` with the natural-language question in `reply`; continue through the existing `reply_to` field. `unsupported_capability` yields `unsupported`. Inconsistent provider assessments fail preparation with sanitized diagnostics. This optional metadata changes no endpoint, request shape or model validation; historical interactions need not contain it.

## Durable local requests

Create `request.json`:

```json
{
  "request_profile":"awm-adm-request/2",
  "engine_profile":"finite-v0",
  "idempotency_key":"inspect-capabilities-1",
  "query":{"op":"capabilities"},
  "limits":{"max_work":100000,"max_duration_ms":5000},
  "on_gap":"report"
}
```

```sh
python3 scripts/api_client.py /api/v1/adms/ADM_UUID/requests --method POST --body request.json
python3 scripts/api_client.py /api/v1/adms/ADM_UUID/requests/REQUEST_UUID
```

An optional `If-Match` header contains the exact revision UUID displayed by the client (this bounded API profile accepts one bare ID, not HTTP ETag lists or wildcards). A newly submitted request checks it inside the enqueue transaction; mismatch returns `409 stale_context`. A matching idempotent replay returns the original resource before this precondition is evaluated. Clients omitting the header pin the current revision at receipt.

Submission durably commits the normalized envelope, pinned revision/context and `request.received` event, then returns `202`. The scheduler serves at most one request per ADM concurrently, subject to the global compute cap. Request scheduling rotates across ready instances. All computation uses bounded local child processes outside SQLite write transactions; model validation and execution share the same work/time budget. Closing the client leaves the request intact.

The same lifecycle accepts `capabilities`, `evaluate`, `check_claim`, `find_plan`, `check_certificate` and `explain`. The latter accepts a recorded `result_id` from the same ADM; it describes that historical result, preserving its original context. It cannot resolve a result from another instance.

| Status | Meaning |
| --- | --- |
| `received` | Persisted and awaiting local capacity. |
| `evaluating` | A current attempt has a finite lease and is executing. |
| `succeeded` | A checked local result and its event committed together. |
| `inconclusive` | Work/time/process interruption prevented a conclusion. No learning gap is inferred from exhaustion. |
| `needs_input` | Unsupported/missing model content, invalid local query/proof, or changed owner context needs attention. |
| `failed` | An operation/child result could not be safely completed. |
| `cancelled` | Cancellation or archive won publication authority. |

`waiting_for_learning` is emitted only when an explicitly authorized durable episode is attached. The worker claims one bounded acquisition at a time; gateway readiness indicates dispatch capability, not an active call.

Successful results use the AWM-ADM envelope around the unchanged finite result. It binds ADM, request, attempt, theory root, support root, owner epoch, semantic query digest, original selection intent and resolved actions. `module_all` differs from an explicit action list, including an empty list. A replayed witness, shortest action count, bounded no-plan conclusion and unreachability are separate claims. Lean kernel checking and exhaustive finite correspondence remain separate; the interpreter and translator are trusted.

The resource includes both `pinned_context` and `current_context`. Historical results retain their original bindings when mode/requirements change. Installing a policy performs local conformance checks before an expected-epoch commit; concurrent changes reject stale installation. Owner epoch changes fence outstanding requests and cancel their compute children. New work uses the current policy; past answers are not rewritten or promoted to current-policy results.

`POST /requests/{id}/cancel` is idempotent and fences queued/running attempts before stopping their child. Completed outcomes remain unchanged. `POST /requests/{id}/retry` deliberately retries an inconclusive/failed/needs-input local request with a fresh attempt, preserving its most recently pinned revision and original query meaning. A changed owner epoch requires a new request. Restart and expiry reclaim a running attempt as `inconclusive`, retain its attempt record and produce an event; they do not automatically repeat it. Queued requests resume normally after restart. No cancelled, expired or old-generation attempt can publish.

List requests with `after` and `limit` (1–100). Lists return bounded request summaries (without result payloads) and an optional `next_cursor`; retrieve an individual request for its result and attempt history. Active requests use bounded queue occupancy; retained requests, attempts, operations and revisions use disk capacity. Completed history does not fill active queue slots. Exhaustion rejects new growth explicitly; automatic request deletion or idempotency expiry is not implemented.

## Durable events and independent consumers

```sh
python3 scripts/api_client.py '/api/v1/adms/ADM_UUID/events?after=0&limit=50'
python3 scripts/api_client.py /api/v1/adms/ADM_UUID/events --events
```

Polling and SSE read the same transactional outbox. Polling returns `items`, `cursor`, `earliest_cursor` and `latest_cursor`. SSE uses stable `ADM_UUID:SEQUENCE` event IDs; reconnect with `Last-Event-ID`. A cursor from another ADM is rejected. Delivery is at least once: deduplicate by event ID. SSE connections are bounded to 15 seconds and 32 simultaneous streams; reconnect normally. `?once=true` returns one current batch for clients/tests. Expired credentials or history gaps during a stream produce a `control` event and close the connection.

`POST /event-consumers` creates a cursor bound to the workspace actor. `PUT /event-consumers/{id}/cursor` advances only that workspace's consumer monotonically. Each ADM retains at most 100 consumers. Acknowledgment does not delete events or affect another consumer.

The owner may explicitly prune an event prefix with `POST /events/prune` and `{cursor:N}`. This affects event delivery history, not requests, results, model versions or idempotency. Lagging cursors receive `410 cursor_expired`; retrieve `/event-window`, reload current resources, and resume at the reported earliest cursor. The owner retention preview reports an eligible age-based event prefix. Automatic deletion and wider evidence garbage collection remain unavailable; see [OPERATIONS.md](OPERATIONS.md). No global order across ADMs is implied.

## Storage, errors and recovery

A learning episode stopped before dispatch because its assembled provider request exceeds input capacity has `reason: invalid_limits` and `failure_diagnostics` with `stage: provider_reservation`, `code: input_capacity_exceeded`, a fixed readable `message`, integer `required_input_reservation` / `available_input_reservation`, `measurement: conservative_input_estimate`, and `provider_call_dispatched: false`. These figures describe the rejected call, not measured tokens or the whole task's usage. Direct Teach exposes `failure_code: invalid_limits` and `failure_diagnostics: {stage: learning, code: learning_failed, items, complete}`; each item binds `objective_id`, `episode_id`, `reason` and `diagnostic`. Items are bounded to 20. Mixed source/learning failures preserve the learning entries in `learning_failures` with their own completeness flag. The execution steps and unresolved summary items also carry the diagnostic. Clients should explain this capacity stop separately from a logical conflict, provider outage or unsupported model capability. Older records can lack these fields; do not infer missing sizes or redispatch on reads.

Schema 3 extends owned schemas 1/2 transactionally with credentials, model operations, immutable revisions, requests, attempts, events and consumers. Existing initialized models and private operator results survive migration. The registry and per-ADM databases retain separate transactions. Creation uses durable intent reconciliation; request outcome and event commit in one ADM transaction. Future schema versions and foreign stores remain rejected. This is one storage owner on a local filesystem, not a multi-replica service.

Errors use `awm-adm-error/2` with a stable code, retry class and bounded application-authored diagnostics. Malformed/duplicate-key/nonfinite/deep/oversized JSON is rejected before business logic. Framework validation does not echo supplied values. Error envelopes omit internal exception strings, credentials and raw provider error bodies. Owner-only learning resources expose bounded structured proposal output and local diagnostics for review, never hidden reasoning or saved credentials.

The [runtime guide](RUNTIME.md) covers Docker limits and shutdown. The [validation register](TESTING.md) records actual checks. Domain content stays in instance data and fixtures; none of these endpoints defines a product-wide domain.

Primary implementation references: [FastAPI security and constant-time comparison](https://fastapi.tiangolo.com/advanced/security/http-basic-auth/), [SQLite transactions](https://www.sqlite.org/lang_transaction.html), and [SSE reconnection and event IDs](https://developer.mozilla.org/en-US/docs/Web/API/Server-sent_events/Using_server-sent_events). The installed Starlette response implementation supplies bounded ASGI streaming; no in-memory-only notification bus is used.

Request and revision lists accept `order=asc` (default) or `order=desc`, rejecting other values. The numeric cursor denotes the last sequence returned; descending pages select lower sequences. Owner requirement reads bind the returned policy and epoch to the same immutable revision.

## Managed learning resources

The [learning API](LEARNING.md#api-resources) retains learning diagnostics, `/dispatches`, per-ADM `/episodes` and candidate review routes alongside the single `/connection` controls. [OpenAPI](../contracts/openapi.json) contains the complete implemented schemas. Provider output cannot change connection settings. Pending requests expose durable learning job IDs; a successful publication may repin a new local attempt only for explicitly authorized learning interests. `initial_revision_id` and each attempt's `revision` preserve historical pins. Interruption never retries an uncertain provider call.

The [language API](LANGUAGE.md#api-resources) adds local/optional external interpretations, explicit confirmation, vocabulary and bounded conversations. Local interpretation accepts scoped submit authority; provider interpretation, vocabulary edits and teaching proposals require owner authority. Interpretation confirmation creates a normal request with the same local result and lifecycle contracts.

## Manual sources and historical facts

The [source guide](SOURCES.md) defines the implemented immutable intake, explicit extraction, owner projection policy, reviewed admission, corrections/support holds and durable `lookup_fact` interface. Source text remains untrusted data. The [feed guide](FEEDS.md) defines implemented standing policies, finite processing reservations, explicit reprocessing, bounded history and coverage transitions. See [release scope](RELEASE.md) for supported capabilities and limits.

## Service operations

`GET /api/v1/operations` returns up to 50 operation summaries without payloads. Optional `since_ms` is an inclusive receipt-time lower bound in Unix milliseconds, applied before the limit; optional `include_deletions=true` combines deletion status with create/export records and sorts newest first by receipt time (operation identity breaks ties). Summaries include `created_at_ms`. Defaults preserve the unfiltered create/export list. The console requests the preceding seven days; older records remain stored and readable by ID. Deletion responses also include `created_at_ms`; `/deletions?scope=active` retains older unfinished operations and their existing explicit retry path. Reading these lists does not advance or retry work.

`GET /api/v1/operations/diagnostics` returns an local report capped at 1 MiB: process timing/work counters, persistent queue/status counts, app-store bytes, provider accounting and retention eligibility. `GET /api/v1/operations/retention` returns the retention preview. Neither includes raw source/model/query/credential content. Metric counters reset at process start; persistent accounting does not.

Service backup and restore use an offline operator CLI, never public API filesystem paths. They require stopped storage owners and a fresh destination. [Operations contract](OPERATIONS.md)

## Provider failures and intake

Connection failures, malformed or incomplete output, transport errors and unknown usage are retained with bounded diagnostics. These do not imply insufficient credit or a free call. A stopped or unavailable connection prevents new provider work; accepted local execution remains independent. No automatic retry is issued for an uncertain call.

[Ask](ASK.md) defines checked interpretation, local result bindings and separately labeled narration. [Intake](INTAKE.md) defines uploads, automatic source checking and append-only producer routes. Exact technical records remain inspectable through local endpoints; the console presents readable outcomes.

## owner model lifecycle

[Model lifecycle](MODEL_LIFECYCLE.md) adds local `PATCH /api/v1/adms/{adm}/name`, `DELETE /api/v1/adms/{adm}` and bounded `/api/v1/deletions` progress/retry routes. Named deletion commits the access/publication fence before cleanup. Existing AWM-ADM model routes subsequently return `410 gone` (revoked credentials fail earlier); export/import operation records no longer expose that model's payload. No provider call is issued by these controls. Snapshot copies and shared connections retain their independent identities.

## Connector revision and admission metadata

Direct Ask/Teach accept an optional `If-Match` revision ID. The connector supplies it on every new submission. The service resolves an identical idempotent replay before testing freshness; stale new work returns `409 stale_context` before provider dispatch. A changed body under an existing identity remains a conflict.

Teach views include typed `admissions`, projected from retained local receipts. Each identifies its objective, receiver sequence, actual status/mode, base and decision revisions, accepted revision, declaration/support effects and checked diagnostics when available. Classifications distinguish `accepted`, `preservation_conflict`, `checked_violation` and `unresolved`. Backward rejection of a replacement is not a proof of logical contradiction. Older receipts may lack added revision/effect metadata; missing values stay null. Both acquisition and source-projection receipts are included, ordered by receiver sequence. Accepted `effects.change_report` compares checked before/after definitions and evidence; `teaching.summary.changes` combines bounded publication reports with receipt/revision references. Preserved dependent definitions are distinct from logical rule changes even if their artifact IDs were replaced. Completeness and abbreviation flags are explicit; no receipt implies every objective succeeded. See [change reporting](CHANGE_REPORTING.md).

## Temporal evidence

Typed temporal evidence uses `query_evidence` on the same durable request route. Its five intents, semantic catalog, result metadata, bounded collection cursors and snapshot feature envelope are specified in [Temporal evidence](TEMPORAL_EVIDENCE.md). Current material-aware preparation uses reply `/5` with `evidence_scope`; earlier reply/profile readers remain selected by retained task provenance.

## Preparation provider failures

A failed Teach preparation retains its specific failure_code and optional failure_diagnostics in task and interaction history, including dispatch identity, effective call limits, observed timing, known usage and uncertainty. See [provider failures](PROVIDER_FAILURES.md).

All purposes share `[llm.call]`: 256,000 input-reservation units, 32,768 output tokens and 360,000 ms. Omitted/partial call fields resolve from installation policy; explicit smaller values remain effective. Aggregate defaults derive from permitted calls: a two-call Ask uses 512,000 input / 65,536 output and fifteen minutes; a default three-call episode or Teach acquisition objective uses 768,000 / 98,304 and twenty-two minutes. Six-call source children and twenty-call standalone feeds derive matching token envelopes, with local-work bounds independently effective. Standing feed waiting is not provider execution.

A ready grant has sixty seconds of queue time. Provider expiry begins at claim; insufficient parent capacity is diagnosed before dispatch. A separate captured three-second delivery grace permits result recording, never further provider execution. Late payloads cannot publish or answer, although known usage can settle. Grants reserve the captured output ceiling and measured conservative input; unknown usage stays reserved. Old captures and same-identity replays do not change with configuration. Dispatch reads expose execution_limits and known queue/aggregate/provider/delivery deadlines. Paths, plugin signatures and model validation remain unchanged.

## Catalog selection and teaching-intent metadata

`POST /api/v1/adms/{adm}/teach` supports optional `knowledge_intent: {"role": "adopted_rule", "basis": "Caller-established agreement and its scope"}`. Allowed roles are `adopted_rule`, `adopted_premise`, `observation`, `unspecified`; basis is 1–2,000 characters. Omission preserves ordinary chat and historical retry identity. Ask does not accept this teaching metadata. The caller must supply its genuine basis; these fields neither authenticate human approval nor establish external truth. Original selected inputs and exact definition/input digests are preserved in `awm-adm-teaching-intent/1` accepted evidence, visible through model/knowledge reads and independent snapshots. Unclassified historical knowledge remains unclassified.

Source-job and feed creation accept optional `catalog_predicates` (1–256 unique known symbols). Selection narrows extraction to exact descriptors in the captured policy and is part of idempotency/pipeline identity. A large unselected external extraction stops with `needs_specification` before dispatch. The whole-model temporal predicate ceiling is 65,536; per-operation, byte, fact and computation limits are independent. Cumulative overflow reports `catalog_capacity_exceeded`, stage `catalog_extension`, and numeric `existing`, `proposed`, `shared`, `required`, `limit`; it never returns raw catalog input. No automatic paid retry is implied.

### Unchanged-rule teaching

The existing Teach endpoint also supports [checked reaffirmation](REAFFIRMATION.md). A clear request to retain an accepted rule can produce a local reuse child with no acquisition call. `teaching.summary.reaffirmed` retains its selected symbols, objective/publication IDs and unchanged-definition result; ordinary `teaching.admissions` retains revision-bound receipts. New endorsement evidence can advance support and revision while the theory stays unchanged. Historical evidence is not relabeled.

## Bounded model access and snapshot transfers

Existing small-model paths and response shapes remain compatible. An oversized whole-object read returns `representation_required`; it never returns silently truncated knowledge. Paged registries/artifacts bind their model and immutable revision or registry generation, return exact totals and completion metadata, and accept at most 100 items per page within a 512 KiB response allowance. A changed cursor binding returns `stale_cursor`. Missing indexes return `index_pending` rather than an empty collection. See [capacity](CAPACITY.md) and the generated OpenAPI for individual routes and parameters.

Use `/adms` or `/adms/{adm}` for model metadata and `/adms/{adm}/knowledge` for searchable accepted knowledge; opening a model does not require `/adms/{adm}/model`. Omit `kind` for all knowledge, or supply `declaration` or `evidence` to filter. Continuation supplies `after` and the first page's `revision`; a changed current revision returns `stale_context`. The console requests up to 30 entries per page, within the same byte boundary, and reads capacity and activity separately.

`GET /api/v1/adms/{adm}/capacity` reports pinned indexed counts, measured storage, reserved future bytes, policy and measurement time. It performs no provider work. `GET /api/v1/settings` includes additive `values.capacity` and `capacity_bounds`; older settings clients retain current capacity values when omitting the new field.

| Snapshot route | Behavior |
| --- | --- |
| `POST /api/v1/snapshot-transfers` | Create an idempotent import or revision-pinned export; return retained status. |
| `GET /api/v1/snapshot-transfers?page=0&limit=20` | Page retained transfers, at most 100 per page. |
| `GET /api/v1/snapshot-transfers/{id}` | Read progress, completion or safe failure diagnostics. |
| `PUT /api/v1/snapshot-transfers/{id}/bytes?offset=N` | Upload at most 1 MiB of `application/octet-stream`; an identical acknowledged chunk is idempotent. |
| `POST /api/v1/snapshot-transfers/{id}/complete` | Finish upload and queue full local validation. |
| `GET /api/v1/snapshot-transfers/{id}/bytes?offset=N` | Read a bounded export chunk with total size and digest. |
| `GET /api/v1/snapshot-transfers/{id}/download` | Stream a completed portable export with length and ETag. |
| `DELETE /api/v1/snapshot-transfers/{id}` | Cancel unfinished work or release retained staging; preserve a completed imported model. |

Import input supplies `idempotency_key`, `kind: "import"`, `name` and exact `bytes`; `digest` is optional. The actual archive hash, artifact digests, full closure, model semantics and requirements are always checked. Export supplies `idempotency_key`, `kind: "export"`, `adm_id` and `revision_id`. Upload completion is not acceptance. Poll to a terminal status and use the returned independent model identity. No transport uncertainty triggers an automatic resubmission.

Binary uploads retain the same Host/peer/origin protection as JSON APIs. Only the exact snapshot chunk route accepts binary content; ordinary metadata remains bounded JSON. Internal database paths, snapshot handles and output capabilities are never public request fields.


Settings also returns `values.model_work`, `values.local_request`, `work_bounds`, `request_bounds` and read-only `fixed_bounds`; see [Service settings](SETTINGS.md). Omitting these optional working/request groups on PUT preserves current values. Teach accepts up to eight linked inputs within 128 KiB canonical encoded input data. HTTP 422 `capacity_exceeded` includes safe `details` with `resource`, `scope`, `units`, `required`, `limit` and dispatch/publication state; it is not a request for source-policy clarification.

Attachment enumeration is paged: `GET /api/v1/adms/{adm}/attachments` accepts `before` (nonnegative sequence cursor) and `limit` (1–100, default 100). Its newest-first response includes `items`, `has_more`, `next_cursor` and per-item `sequence`. Follow the returned cursor to reach older originals. No listing starts extraction.

Installation Settings also exposes optional `values.learning_attempts` and read-only `learning_attempt_bounds`. Omitted values preserve the current setting. New Teach/direct learning work captures the setting; complete workflow budgets derive from it. Learning failures expose `learning_call_limit_reached` or `learning_token_limit_reached` with numeric resource usage and unfinished-definition counts, retained in objective/interaction diagnostics. No automatic retry follows exhaustion. See [Settings](SETTINGS.md) and [limits](LIMITS.md).

Repair-context diagnostics use `scope: internal_repair_context`. `repair_context_capacity_exceeded` / `repair_context_unavailable` include `provider_call_dispatched: false` and required/available bytes when known. `repair_context_requested` includes `provider_reported: true` and `provider_call_dispatched: true`; it records the provider's structured request for internal repair information. Ordinary `needs_evidence` remains distinct. These reasons and diagnostics survive episode, objective and interaction reads, and do not imply a new user-owned evidence gap or permission to resubmit automatically. Original provider output stays in the retained bounded diagnostic record.

Representation diagnostics use `scope: representation`, with reason `representation_revision_requested` for a provider's structured `needs_replanning` stop, or the existing `no_progress` reason for unchanged construction. They include `calls_used`, `calls_limit`, required/constructed/missing counts, a bounded `missing_symbols` list and `missing_symbols_complete`, `helper_scope`, `checked_error`, and an optional `provider_report` explicitly marked `provider_report_not_verified`. `automatic_replanning` is false for the immutable stopped episode. A covered task may separately perform one bounded representation repair; see [repair policy](LEARNING.md#bounded-representation-repair). An expression that is complete but fails local admission is still rejected; a preparation marked ready is not a guarantee of successful construction. These diagnostics propagate through episode, task and interaction results without changing their identities or authorizing retries.

Teach preparation can fail with `representation_capacity_exceeded` before construction. `failure_diagnostics` identifies `authority: local_structural_check`, `stage: representation`, `scope: representation_capacity` and `checked_capacity` containing `input_assignments_lower_bound`, `count_exact`, `validation_work_lower_bound`, `work_bound_exact`, `available_validation_work`, `interface_count`, `largest_interfaces` and `interfaces_complete`. Paths reference prepared child/header indexes; counters are not provider token usage. Successful specifications retain `representation_assessment`, a lower-bound check with `semantic_scope_verified: false` and `full_validation_required: true`. Construction `representation_revision_requested` remains provider-reported; `no_progress` is checked progress stopping. These fields do not authorize automatic retries or establish source fidelity.

Admission exhaustion retains `resource_exhausted` diagnostics with `stage: admission`, the checked `phase`, `symbol`, `symbol_inputs_completed`, `budget` (work/time usage, effective limits and exhausted dimensions), `authority: local_checker` and no automatic retry. Fields unavailable from older receipts remain unknown. The per-objective receipt stays inconclusive/unresolved; earlier accepted objectives are not revoked. A failure outside a symbol check reports `stage: local_computation` instead.

Representation stops retain optional `provider_report.representation_issue` in `failure_diagnostics`, with affected interface, source input/quote, missing distinction, proposed change, field-truncation markers and literal-reference checks. These checks confirm references only; they do not verify the provider diagnosis. Historical records may omit these details. The existing public routes and request shapes are unchanged; see [representation diagnostics](LEARNING.md#composed-construction-and-representation-feedback).

Condition mappings and typed contrast checks are retained in task specifications and child construction context as `condition_coverage`. They are provider-proposed metadata, not owner requirements or model evidence. Invalid mappings return preparation diagnostics at `stage: condition_coverage`. The `issues` array locates the entry/case/field with zero-based paths; codes distinguish `invalid_case_json`, `invalid_case_arguments`, `case_type_mismatch`, invalid references and `indistinguishable_cases`. Argument failures include `parameter_index` in declared order; conflicting results include `related_path` to the original case. Missing coverage includes `interface_path` to the uncovered prepared interface. Values and arbitrary exception text are omitted. Each parameter retains its type bound; combined input work uses the separate feasibility/admission budget. Task details retain `execution.steps[].representation_repair` (original episode, preparation grant, outcome, fresh contract and remaining calls) and `previous_episodes`; the submitted interaction ID and public request fields remain unchanged. Clients continue polling the same interaction during repair and must not submit a duplicate Teach. Terminal failures do not authorize another call.

Teach interaction steps may include `repair_history` (`adm-representation-repair-history/1`). The same record accompanies terminal learning diagnostics and completion summaries. It separates structural interface changes from unverified provider issues, accounts for original construction plus repair preparation plus subsequent construction, and identifies `representation_repair_limit_reached` without changing the primary failure code. Counts are reserved-or-used attempts, not billing; unavailable historical details remain null/incomplete. `helper_capacity_exceeded` in episode checked feedback identifies an excessive private-interface work lower bound; that proposed draft update was not retained. These additive diagnostics do not change submission, revision or idempotency contracts.

### Preparation capacity and contrast diagnostics

`preparation_assessment` can have kind `representation_unresolved` for resource-only assessments while the terminal workflow status remains `unsupported`. Its `capacity_assessment` (`adm-capacity-assessment/1`) distinguishes an unmeasured provider report, a locally measured candidate lower bound within budget, and an exceeded candidate lower bound. None proves semantic completeness or impossibility of other representations. No automatic provider retry follows. Exact statuses and current reply schemas are in [preparation readiness](PREPARATION_READINESS.md#capacity-claims-and-condition-review).

Current `condition_coverage` entries add nullable `contrast` metadata. Input mappings identify two case indices and isolated varying paths; failures carry safe indexed `issues` at the contrast field, with codes for missing/invalid contrasts, overlapping paths, unchanged paths/results or unrelated variation. Existing references, typed cases and collision checks remain mandatory. This is provider-proposed review metadata, not owner requirements or proof.

`repair_history.capacity_assessment` exposes the terminal repair measurement when supplied. `interface_changes.added_components` lists any added reserved component functions; they share the same immutable child contract, provenance, attempt budget and atomic publication. Historical entries may omit these fields. Public request paths and caller inputs are unchanged.

The bundled native connector exposes `preparation_assessment` alongside the existing outcome and failure fields; its bounded projection and historical compatibility are described in the [plugin guide](../codex-plugin/README.md#preparation-failures). Direct Ask continuations have a fixed four-message bound including the first question, independent of the Teach-specific `model_work.teach_messages` setting. Refusals report the linked-message count and channel scope without creating work.

## Capability and workflow metadata

Direct interactions add optional `workflow_outcome`, a deterministic bounded summary of retained state, exact publications, dispatch uncertainty and continuation. Admission views add compact `task_case_check` and `capability_metadata` references. Existing statuses and routes are unchanged. Paged knowledge rows may include compact `capability` meaning/scope; exact records remain ordinary evidence artifacts. See [workflow outcomes](WORKFLOW_OUTCOMES.md) and [capability quality](CAPABILITY_QUALITY.md).
