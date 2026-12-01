# Service settings

**Settings**, immediately below **Operations**, controls the shared provider-call policy, installation-wide model/storage capacities, teaching/source working limits and local request budgets. The console displays timeout in seconds. The API and configuration file use milliseconds.

| Setting | Default | Supported range |
| --- | ---: | ---: |
| Input reservation ceiling per call | 256,000 | 1–1,050,000 conservative input units |
| Output token ceiling per call | 32,768 | 1–100,000 tokens |
| Provider execution timeout | 360 seconds (6 minutes) | 0.001–600 seconds |
| Learning attempts per objective | 3 | 1–100, subject to the episode envelope |
| Accumulated temporal predicates per model | 65,536 | 1–65,536 |

Input reservation measures the full provider wire conservatively, not actual tokenizer usage. The selected provider/model must support the requested limits. These are operating bounds, not spending allowances. Per-request catalog working sets, source/fact counts, bytes, local compute and finite workflow call counts remain separate. See [Execution bounds](LIMITS.md).

## Saving and persistence

One Save applies validated values atomically. No restart, connection test or provider request occurs. The durable registry record overrides `[llm.call]` and the resolved startup capacity policy described below. Before a save, those startup values apply. Reading or reloading the page never creates an override. A paired service backup includes settings; a model snapshot does not change the destination installation’s settings.

New work captures the policy at creation. Existing tasks, connection tests, grants, feeds and identical request replays keep their captured limits, including reservations and deadlines. Newly submitted clarification continuations capture current settings. Lowering the predicate cap does not truncate or invalidate accepted knowledge or prevent snapshot reads; a new independent import must fit its captured destination limits. An existing catalog above the configured cap can remain unchanged or shrink; increasing its active count is refused until the cap permits growth. Started Teach tasks retain their captured growth cap. Historical tasks without that field retain the structural ceiling of 65,536. Direct policy changes check growth at entry.

The console has no background form refresh. Invalid saves leave the draft and all saved values intact. Concurrent edits return a clear reload message; **Reload saved settings** discards the draft. An identical save replay succeeds without creating another revision.

Historical Ask/Teach work that has no captured shared call policy stops before a new provider stage with `stale_context`; saving Settings cannot retroactively authorize it. Its records, accepted knowledge and existing grant accounting are preserved. See [retained-work limits](LIMITS.md#shared-provider-call-policy).

## API

`GET /api/v1/settings` returns `revision`, current `values` and startup `defaults`. `PUT /api/v1/settings` accepts:

```json
{
  "expected_revision": 0,
  "values": {
    "llm_call": {
      "max_input_tokens": 256000,
      "max_output_tokens": 32768,
      "max_duration_ms": 360000
    },
    "learning_attempts": 3,
    "catalog_predicate_limit": 65536
  }
}
```

Use the revision returned by GET. A different concurrent edit returns HTTP 409 `settings_conflict`; invalid values or incompatible derived workflow bounds return HTTP 422. Successful saves return the current record. The normal local-access and cross-origin protections apply. The project plugin does not expose a settings mutation tool.

Owned schema 20 retains the singleton settings record and stores checked artifact/registry references with restartable migration. Existing model artifacts, history, evidence, connection credentials and provider accounting are preserved. Old binaries cannot open the newer store; rollback requires the corresponding pre-upgrade paired backup.

## Model and storage capacities

The additive `values.capacity` object uses `adm-capacity-policy/1`. It controls predicates, entities, scopes, total declarations, facts, each language map, source identities, active queue items/bytes, reachable artifacts, snapshot payload/archive bytes, and model/installation retained storage. Facts count within total declarations. Counts and bytes apply independently. `capacity_bounds` in GET reports the verified configuration range and units for each field. The console uses these bounds and preserves drafts until an explicit Save or Reload.

`catalog_predicate_limit` remains the compatibility authority for the predicate value; the service normalizes its capacity mirror when saving. An earlier client that omits `capacity` preserves current capacity settings. Settings changes do not alter old captured work. Lowered registry limits allow unchanged/shrinking active sets but reject growth. Retained evidence is never removed to fit a smaller setting. See [capacity contracts](CAPACITY.md) for reservations, verification gating, transport and local maintenance.

Default accumulated capacities are 65,536 each for entities, scopes, declarations, facts, each language map and source identities; 524,288 reachable artifacts; 2 GiB snapshot payload; 2.25 GiB archive; 16 GiB retained model storage and 64 GiB installation storage. Active work defaults to 1,000 items and 64 MiB per model. These limits are independent: facts are a subset of declarations, and registry combinations do not automatically create facts. An explicit `[capacity]` group supplies the unified startup policy. When absent, legacy customized runtime storage/queue and source entity/scope/fact/predicate fields map to the corresponding policy fields; saved Settings then override startup defaults.

## Model working limits and local requests

The additive `values.model_work` group controls the following working sets. These defaults apply to new work. A complete original plus its explicitly linked clarification messages must fit both the message and encoded-byte limits; unrelated chat history is separate.

| Field | Default | Editable range |
| --- | ---: | ---: |
| `model_count` | 10 | 1–100 active models |
| `teach_input_bytes` | 131,072 (128 KiB) | 1,024–131,072 encoded bytes |
| `teach_messages` | 8 | 1–8 Teach messages, including the original request |
| `teach_objectives` | 4 | 1–4 children |
| `teach_interfaces` | 32 | 1–32 authored or reaffirmed interfaces per child |
| `acquisition_bytes` | 131,072 | 1,024–131,072 candidate definition bytes |
| `private_draft_bytes` | 262,144 | 1,024–262,144 |
| `history_turns` | 6 | 1–6 prior owner messages |
| `history_bytes` | 16,384 | 1,024–16,384 encoded bytes |
| `attachment_bytes` | 262,144 | 1–262,144 UTF-8 bytes |
| `source_item_bytes` | 262,144 | 1–2,097,152 UTF-8 bytes |
| `source_batch_bytes` | 2,097,152 | 1–2,097,152 content bytes |
| `source_batch_items` | 100 | 1–1,000 |
| `source_claims` | 100 | 1–100 per extraction |

Source-item bytes cannot exceed batch bytes. HTTP envelope and original-file format limits also apply. Startup runtime/source settings supply applicable defaults; private draft and extraction claim defaults are bounded by the actual validator ceilings (256 KiB and 100). They cannot advertise a larger effective capacity. Existing captured work keeps its own settings. New direct extractions capture their claim cap; new feeds and Teach-managed source work retain the policy of their parent. A new clarification is new work and captures current Settings without erasing its original inputs.

`values.local_request` exposes work units, duration in milliseconds, search states and search memory. Defaults come from `[request]`. `work_bounds` and `request_bounds` in GET give the supported ranges and units. Ask captures its local execution budget when submitted. Direct local requests resolve current defaults at submission. Reducing budgets does not change accepted declarations or already-enqueued requests.

The console displays all these fields alongside accumulated capacity controls. Read-only `fixed_bounds` explains finite carrier, syntax, leaf artifact, draft-evidence, local-maintenance, source-mapping and provider-prerequisite boundaries. They describe the unchanged representation/checking contract, not adjustable storage capacity. Raising a working limit cannot waive any algebraic, source, evidence, conformance or admission check.

Clients should GET, edit the relevant group, then PUT the complete values with `expected_revision`. Omitting `capacity`, `model_work` or `local_request` preserves its currently saved group. Invalid groups are rejected atomically. Model snapshots do not transfer installation settings.

## Learning attempts

`values.learning_attempts` bounds provider attempts per learning objective, including the first acquisition call. A covered Teach objective can spend one remaining attempt on eligible representation preparation; its subsequent construction allowance decreases by that call. See [bounded representation repair](LEARNING.md#bounded-representation-repair). It applies to Teach and direct learning episodes. Startup defaults come from `[learning.episode].max_calls`; three is the standard default. Source extraction item counts and the two-call Ask workflow are separate operations. Parent Teach call/token/time envelopes derive from this setting and the checked plan. No hidden two-call Teach override applies to new work.

`learning_attempt_bounds` reports the effective supported range with the saved per-call limits. The episode retains its 10,000,000 input-unit, 10,000,000 output-token and 24-hour structural ceilings; this permits at most 39 attempts with the standard profile. Incompatible per-call/attempt combinations fail atomically with an explanatory message. Existing clients that omit `learning_attempts` preserve the saved value. Stored settings without the field use the startup policy. Existing tasks keep their own captured budgets, and stopped work is never restarted by a settings change.

A larger maximum allows further checked construction when progress continues; it is not a promise of completion. No-progress, cancellation, unknown outcomes and all representation/admission checks remain effective. Diagnostic messages distinguish exhausted calls from token capacity and show unfinished-definition counts.

The linked Teach-message setting applies only to Teach. Ask retains a separate fixed four-message clarification bound, including the original question; changing Teach capacity cannot block an otherwise valid Ask continuation.
