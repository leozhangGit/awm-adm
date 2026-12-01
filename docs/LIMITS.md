# Execution and storage bounds

Ordinary use requires no monetary allowance, spending form or financial expiry. Finite execution bounds prevent unbounded provider loops and protect local serving capacity. Console, plugin and API requests share the same policy.

The console’s [Settings page](SETTINGS.md) edits the shared call policy, model/storage capacities, working sets and local request budgets. Saved installation values override startup configuration without a restart; new work captures those values.

## Shared provider-call policy

```toml
[llm.call]
max_input_tokens = 256000
max_output_tokens = 32768
max_duration_ms = 360000
```

All provider purposes use this profile: Ask interpretation/explanation, Teach preparation/acquisition/completion, source extraction, feeds, advanced interpretation and connection testing. Ask remains read-only; Teach can publish only locally validated knowledge. No stage-specific cap overrides the common settings.

| Limit | Default | Hard ceiling |
| --- | ---: | ---: |
| Input reservation per call | 256,000 units | 1,050,000 |
| Output per call | 32,768 tokens | 100,000 |
| Provider execution per call | 360 seconds | 600 seconds |
| Ready-dispatch queue wait | 60 seconds | Shared internal rule |
| Finite workflow finishing allowance | 60 seconds | Shared internal rule |
| Worker delivery grace | 3 seconds | Does not extend provider execution |

The complete UTF-8 provider request plus 4,096 framing units is measured before reservation. Instructions, schema, selected history, model context, material and checked feedback all count. This is a conservative estimate, not measured tokenizer usage or a promise about a provider's context window. An oversized request stops before dispatch with required/available figures; it cannot enlarge its cap or silently truncate evidence. Output is a ceiling, not a required response length or expected bill.

Omitted and partially specified API limits resolve from installation policy. Explicit smaller limits remain effective; larger values are refused. Complete values are captured before scheduling. Existing jobs, feeds, grants and same-identity replays retain their original limits. Historical serialized CallLimits defaults do not configure new requests.

Retained Ask/Teach work without a captured shared policy cannot authorize a new provider stage. It stops with `stale_context` instead of borrowing today's settings; accepted knowledge, existing grant accounting and the original submission identity remain intact. Review the retained outcome before deliberately submitting a new request. Replaying the old identity does not restart it.

## Aggregations

For a finite operation permitting N calls, default input/output envelopes are N times the per-call ceiling. Its duration is N times (60 seconds plus per-call duration), plus 60 seconds of finishing allowance. Existing attempt, child, item, no-progress and local-work bounds remain independently effective. Capacity does not cause extra calls or retries.

| Operation | Calls | Input ceiling | Output ceiling | Outer duration |
| --- | ---: | ---: | ---: | ---: |
| One provider operation | 1 | 256,000 | 32,768 | 8 minutes |
| Ordinary Ask | 2 | 512,000 | 65,536 | 15 minutes |
| Default learning episode or Teach acquisition objective | 3 | 768,000 | 98,304 | 22 minutes |
| Six-call source batch | 6 | 1,536,000 | 196,608 | 43 minutes |
| Twenty-call finite batch | 20 | 5,120,000 | 655,360 | 141 minutes |

Teach captures a finite root envelope before preparation and narrows it to the checked plan: one preparation, up to the configured number of objectives, then one completion explanation. Each acquisition objective uses the captured `learning_attempts` setting; source objectives allow six extraction calls and checked reaffirmation uses no acquisition calls. With the default three learning attempts, one acquisition objective permits five total calls / 36 minutes; four acquisition objectives permit fourteen calls / 99 minutes. Before preparation, reserve `2 + objective_limit * max(learning_attempts, 6)` calls, then narrow to `2 + sum(actual child call counts)`. There is no separate two-call acquisition override. Raising attempts recalculates parent call, token and time envelopes together.

These provider aggregation figures exclude the shared local maintenance envelope: new maintenance-enabled orchestration adds at most 900 seconds once per operation, shared by its local phases. Explicit smaller total bounds remain effective. These are worst-case bounds, not typical waiting times or promises of learning success. Work finishes as soon as it completes or cannot continue.

**Learning attempts per objective** is editable in Settings and defaults to `[learning.episode].max_calls` (three). It includes the first acquisition call. Direct episodes inherit the same setting; explicit smaller episode limits remain effective. The supported numeric range is 1–100, subject to the unchanged episode envelope ceiling of 10,000,000 input units, 10,000,000 output tokens and 24 hours. Settings reports the effective maximum for the current per-call limits (39 at the standard profile), and incompatible combinations are rejected before saving. No-progress stopping remains two unchanged draft/error comparisons, capped by the permitted attempt count. Completion, cancellation, missing evidence, uncertainty and local-resource exhaustion may stop work sooner.

Each new Teach request captures the attempt policy explicitly. Tasks without this capture retain their original two-call allocation; stopped tasks are not restarted or given additional calls when settings change. Known/unknown usage and historical limits remain intact. The provider receives service-authored call usage, remaining attempts including the current call, and outstanding-definition counts. Guidance asks for complete supported definitions when feasible, never invented behavior or relaxed validation. Partial output remains private.

Episode exhaustion reports `learning_call_limit_reached` or `learning_token_limit_reached`, the resource, used/limit/required/available counts, call counts, and required/constructed/missing definition counts. The local message identifies unfinished work and says no additional call was dispatched. These diagnostics survive episode, objective, completion summary, interaction and plugin reads. Historical `quota_exceeded` records retain their original diagnosis.

Repair-feedback packets retain a 16 KiB encoded-byte bound independently of provider output limits. Required checked errors take precedence over optional output excerpts; shortening an excerpt must not remove the missing-symbol/dependency list or counterexample. An essential-context overflow or retained omission stops locally with `repair_context_capacity_exceeded` / `repair_context_unavailable` before another dispatch. A provider request for internal diagnostics returns `repair_context_requested`, distinct from a domain/source `needs_evidence` report. See [checked repair feedback](LEARNING.md#checked-repair-feedback).

A dispatch is counted once against each applicable parent and once in global usage. Known usage settles the global reservation, including failed known calls. Unknown dispatched calls retain reservations. Smaller explicit aggregate budgets stay effective. A new call is refused if its parent cannot fit the captured execution and delivery time; it is not squeezed into the parent's final seconds.

Standing feeds may wait for material without a provider timeout running. Their lifetime item/call/token/work bounds stay finite. A default twenty-call feed derives 5,120,000 input and 655,360 output units; local-work limits may permit fewer items. Each processing unit has bounded queue/execution time; Teach-managed feeds also obey their finite parent. Feed lifetime reservations are conservative and are not refunded.

Derived feed token envelopes must also fit the public feed schema's lifetime bounds. An oversized envelope is refused before creating work, with `aggregate_exhausted` and required/available values. Call count is a ceiling, not a guarantee: explicit smaller lifetime token budgets may stop the feed before that many calls.

## Timing and diagnostics

A ready grant gets a sixty-second queue deadline. Provider expiry starts at claim and cannot be renewed by restart or redispatch. Undispatched expiry is queue_timeout, with no provider charge. Aggregate exhaustion is distinct from provider_timeout. The gateway bounds the whole transport, including response reads. A gateway_wait timeout identifies where waiting ended, not whether networking, scheduling or generation caused it.

Claim also captures a result-delivery deadline three seconds after provider expiry, bounded by the parent deadline. This allows an in-flight callback to arrive without racing the application's timeout sweep; it cannot authorize execution after provider expiry. After the delivery deadline, a completed response may settle known usage but cannot supply new knowledge or an answer. Retained leases without this field keep their original expiry.

Human clarification waits do not expire financial authority. An explicit reply starts a bounded continuation, without retrying an uncertain call. Polling, configuration changes and restart make no provider request.

Pre-dispatch capacity diagnostics report scope, required/available values and `provider_call_dispatched: false`. A checked provider-plan working-cap rejection records that its preparation call was dispatched; no configuration or learning has started. Dispatch reads expose execution_limits with captured call, queue/aggregate deadlines, provider expiry and delivery deadline where known. Provider diagnostics retain measured timing and reported usage separately. Historical unknown fields remain unknown. See [provider failures](PROVIDER_FAILURES.md).

## Other independent bounds

| Area | Current behavior |
| --- | --- |
| Direct input | 65,536 characters; HTTP JSON body at most 2 MiB |
| Selected context | Up to six prior owner turns / 16 KiB, configurable in Settings; same model and channel |
| Teach lineage | Up to eight linked inputs / 128 KiB canonical UTF-8 JSON, including metadata; configurable for new work |
| Teaching definitions | Up to four children, 32 interfaces each and 128 KiB acquisition contract per child; configurable downwards |
| Attachments | UTF-8 Markdown/text/JSON/JSONL; 256 KiB original bytes each; finite selected scope |
| Provider transport response | 2 MiB; semantic schema/content bounds still apply |
| Local request | One million work units / ten seconds by default; model maintenance shares a separate durable 100-million-work / 900-second envelope |
| Serving/background | Separate bounded process capacity and fair scheduling |
| Intake | Finite backlog, item/call/token/work reservations, throttling and explicit stop/finish |
| Storage | Finite records and bytes; refuse new work instead of discarding accepted evidence |

Compute, Lean, SQLite locking, asynchronous HTTP, health checks, process leases, shutdown and credential lifetimes are separate. A plugin HTTP request need not remain open for six minutes. Local reasoning, search and proof defaults are unchanged. Resource exhaustion is inconclusive, not a contradiction or proof of impossibility.

Configuration uses awm-adm-config/3. Convert an older file offline with `.venv/bin/python scripts/convert_llm_config.py old.toml new.toml`, then review the mapping and validate the new file. Custom legacy limits require all three explicit choices: --input-reservation, --output-tokens and --timeout-seconds. Original files and retained work are not modified; mixed old/new keys are refused. No active daily financial/call/token quota gates new work. Historical accounting and lifecycle specification records remain available.

## Temporal evidence

The accumulated temporal catalog has a configurable growth cap, default and hard ceiling 65,536, for unique predicates. Entities and normalized scopes have independent accumulated capacity settings; structural ceilings are 65,536 each and the installed verified profile determines available settings. It is a sparse registry, not a Cartesian set of asserted facts. A single proposed Teach mapping remains bounded to 32 predicates and 4,096 possible addresses. These working-set limits do not constrain the accumulated predicate count. Capacity failures expose existing/proposed/shared/required counts without echoing the submitted content.

Preparation and Ask expose at most 256 policy predicate descriptors with explicit completeness metadata; Ask retains up to 32 relevant snapshot metadata profiles within 32 KiB, explicitly marking partial coverage; lexical selection is a retrieval hint, not exhaustive semantic matching. Teach supplies its selected predicates to extraction. Direct extraction and feeds accept optional `catalog_predicates` (1–256 distinct known symbols). Larger external extraction without a selection stops before dispatch; it never silently drops source coverage. New temporal bindings retain only the descriptor/entity/scope needed for that fact, preserving exact identities and old artifacts.

An extraction has at most 100 claims and a collection page at most 100 items. Exact replacement uses the full locally resolved dependent closure; the 32-entry authored-interface bound does not truncate preserved knowledge. Existing source, fact, byte, snapshot, language-catalog, work/time and task limits remain independent: 65,536 is a predicate-count ceiling, not a guarantee that any catalog of that size fits every configuration or that an entire large codebase can be analyzed in one call. Exhaustion remains explicit and inconclusive. Legacy projection profiles keep their existing bounds and serving paths.

A checked reaffirmation child makes no acquisition call. Its root provider envelope counts preparation and completion plus any other learning/source children; local compute, retained receipt, snapshot and evidence-size limits still apply.

See [Model capacity and storage](CAPACITY.md) for accumulated registries, revision deduplication, transfer bounds, queue/history separation and captured capacity diagnostics.

## Whole-call context selection

Ask and Teach preparation, including bounded representation repair, size optional model/catalog/source/history views against the captured complete-wire input reservation. Each starts with a byte window of at most one quarter of that reservation (up to 256 KiB), then locally reduces optional views if necessary. Partial views retain explicit completeness metadata and replayable selection identities. This is bounded local construction before reservation, not a provider retry. Original Teach inputs, selected materials, independent requirements and exact required dependency closures are never shortened to make a call fit. If the minimum selected context plus mandatory content still exceeds the budget, `input_capacity_exceeded` reports the full required/available estimate and no call is sent. The ordinary preparation context references the original input rather than copying that same text a second time as its objective.

A retained original's size, an acquisition candidate's size and the complete provider wire are separate budgets. Eight inputs need not fit if their encoded bytes exceed 128 KiB. A 128 KiB input packet repeated across 32 declaration-intent evidence records fits the ordinary 8 MB candidate transport in the verified fixture; other evidence and syntax limits still apply. Capacity is not a promise that every valid combination can fit one call.

Conversational helper functions share the captured authored-declaration limit; they do not get another allowance. New executable children receive at most `teach_interfaces - required_interface_count` fresh helper names. The default total remains 32 and no-progress stopping remains effective independently of learning attempts. Existing byte, private-draft, local-work and admission bounds still apply. Required interfaces consume the allowance first; a full required set leaves no optional helper slots.

Preparation derives a finite-input lower bound from all proposed parameter products, transition state/action pairs and goal states, summed across the plan. It compares this with remaining local validation work, not catalog or provider-token capacity. `representation_capacity_exceeded` stops clearly oversized interfaces before construction. Passing this check reserves no extra work and does not guarantee later body, dependency or requirement checks will fit. Counts saturate at the safe JSON integer boundary with `count_exact: false`; diagnostic interface lists are bounded to eight paths. See [preparation feasibility](LEARNING.md#input-domains-and-preparation-feasibility).

Preparation compares an input-enumeration and argument-membership work lower bound with the remaining maintenance budget; body/helper execution, owner checks and later phases cost extra. A bound within budget is not a feasibility guarantee. Admission exhaustion preserves its first work/time limit and phase diagnostics, remains inconclusive and cannot publish that objective. No automatic retry or budget enlargement follows.

Covered executable objectives may spend one of their existing learning attempts on representation preparation after a completed attributable representation stop. Remaining construction attempts decrease accordingly; root token and duration envelopes are unchanged. At most one repair is allowed per objective, with no retry of uncertain outcomes. Coverage metadata has 256 entries, eight cases per entry and 4,096 characters per case JSON field; all existing response and compute limits remain applicable.

Ask clarification chains allow at most four messages, including the original question. This fixed bound is independent of the configurable `teach_messages` limit. A refused continuation retains the earlier interaction and creates no provider call or publication; a complete restated question starts an independent exchange.
