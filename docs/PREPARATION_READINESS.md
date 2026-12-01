# Teaching preparation readiness

Preparation separates missing information from unsupported capabilities before learning begins. A missing date, unit, entity, representation bound, source passage, revision target or adoption decision is an information gap when supplying it would make a supported representation possible. The service asks one focused question. A capability is unsupported when the requested operation or representation remains outside the available contract even with the necessary information supplied.

The provider proposes this classification; it is not a proof of representability. The service validates the assessment structure and derives the workflow outcome. It never infers routing from explanatory wording or treats an arbitrary provider-selected status as authoritative.

Preparation considers the supported finite capability path as well as the scalar evidence path. A sourced observation may describe a conditional function or transition; it need not become an adopted requirement to use that representation. An `unsupported_representation` assessment identifies the precise relationship that cannot be retained across the available paths, rather than reporting a scalar catalog limitation as a limit of the entire ADM. Missing abstraction choices remain information gaps. These are model-neutral interpretation instructions, not additional admission authority or a guarantee that every requested behavior is representable. See [knowledge intent](KNOWLEDGE_INTENT.md).

## Provider contract

Fresh material-aware preparation uses prompt `adm-teaching-preparation/42` and [reply profile 12](../contracts/teaching-measured-reply.schema.json). Preparation without a material manifest uses prompt `/43` and [reply profile 13](../contracts/teaching-legacy-measured-reply.schema.json). Both use the same assessment fields and guidance, independently of the configured model.

Every field is required; inactive arrays are empty and inactive nullable fields are null. Unknown fields are rejected.

| Field | Meaning and local limit |
| --- | --- |
| `profile` | Exact reply profile selected by the dispatched task |
| `message` | Summary, 1–2,000 characters; not a routing instruction |
| `missing_information` | Up to eight gaps: `kind`, `input_ids`, `subject` (1–200 characters), `detail` (1–1,000) |
| `unsupported_capabilities` | Up to four limits: `kind`, `input_ids`, `requested_capability` (1–300 characters), `limitation` (1–1,000) |
| `question` | One natural-language question, 1–2,000 characters, or null |
| `plan` | The complete existing typed plan, or null |
| `condition_coverage` | Proposed interface conditions and typed cases; empty when no executable interfaces are proposed. Input mappings include an isolated `contrast`; other mappings use null. |
| `capacity_candidate` | Up to 128 type nodes and 32 interface headers for a resource assessment, or null; no executable bodies. |

Gap kinds are `meaning`, `entity`, `unit`, `representation_bounds`, `temporal_scope`, `source_material`, `revision_target`, `adoption_intent` and `other`. Capability-limit kinds are `unsupported_operation`, `unsupported_representation`, `unbounded_domain` and `resource_limit`. Each item references one to eight unique, exact supplied input IDs. Blank item descriptions and foreign/duplicate IDs are rejected. The question asks for meaning or evidence, not internal schema repairs or source mappings.

| Checked assessment | Workflow |
| --- | --- |
| At least one gap; no limits; no plan; nonblank question | `needs_input`, displaying the question and retaining a resumable clarification |
| At least one limit; no gaps; no plan; null question | `unsupported`, displaying the limitation summary |
| No gaps or limits; complete plan; null question | Pass the plan to the existing preparation validators, then the normal learning lifecycle |
| Contradictory lists, missing reason/plan, unexpected question or invalid structure | `failed` / `invalid_preparation`, with bounded diagnostics; no learning or automatic retry |

If missing information prevents deciding whether the objective is representable, the provider should clarify it first. It must not invent bounds, silently drop parts of the request or coerce a different meaning to avoid a question. If the available context already supplies the answer, it should use that context.

## Persistence and continuation

The interaction, task and work retain an optional `preparation_assessment` with profile `awm-adm-preparation-assessment/1`, derived `kind` (`missing_information`, `unsupported_capability`, `representation_unresolved` or `ready`), the two lists, the question and `classification_authority: provider_proposed`. Older work has no such field. This diagnostic record grants no model, policy or provider authority.

A missing-information question uses the existing explicit `reply_to` continuation. The original inputs, selected immutable material and question remain linked within the configured eight-message/128 KiB bounds. Clarification survives restart. Reading, polling or replaying the original idempotency key does not create another call. A new user reply authorizes a fresh preparation under the current context fences; no idle wait extends or changes a model's knowledge. The plugin presents the service's question and submits the user's answer through this same interface.

No extraction, acquisition, source-policy installation or publication starts from a non-ready assessment. A ready assessment alone is not accepted knowledge: the original plan grammar, finite carrier checks, exact material/span checks, source semantics, requirements, conflict precedence, dependency handling and admission remain authoritative. Invalid generated plan fields keep their existing plan/type/source diagnostics rather than becoming questions for users to fix.

Source routing distinguishes linked teaching-input provenance from selected extraction material. A missing shared mapping for selected material, or a mapping with no material selection, is an internal preparation failure with safe paths to the inconsistent fields. The service does not ask the caller to supply internal mapping fields, infer an extraction scope, remove selections or retry automatically. Executable observations can keep their original input provenance without requiring scalar extraction; intentional extraction and mixed work keep all mapping checks. See [teaching](TEACHING.md#preparation-inputs-and-evidence).

## Compatibility and assurance

Previously dispatched prompt/reply profiles retain their original decoders. Old unsupported outcomes are not rewritten as clarifications, and failed or uncertain calls are not automatically repeated. The ready-plan grammar is shared with the corresponding non-assessed profile. Provider descriptions explain information gaps and local field bounds; historical dispatched instructions remain intact. See [teaching format and diagnostics](TEACHING.md) for concise objectives, exact original inputs and safe length/count failures. The assessment envelope does not change model formats or algebraic reasoning.

Structural checks cannot prove that the provider chose the right gap or capability category, that its question is semantically complete, or that supplied evidence is externally true. Recorded-provider regressions establish routing, persistence, continuation and unchanged validation. They do not establish live interpretation reliability across arbitrary requests.

[Checked reaffirmation](REAFFIRMATION.md) retains exact accepted definitions and their prior evidence while recording the caller’s linked intent. It requires no acquisition call and is distinct from revising a rule.

A `ready` assessment is provider-proposed readiness followed by local structure and scope checks, not proof that every prose condition has a faithful implementation. The preparation call reviews condition coverage and contrasting cases before fixing signatures. Unspecified observations can remain meaningful inputs or conditional obligations when learning a rule; an actual unresolved meaning choice still requires clarification. See [condition coverage](LEARNING.md#condition-coverage-before-construction).

Ready executable plans include explicit condition mappings and typed contrast cases. Local reference/type/consistency checks remain separate from provider-proposed semantic completeness. An eligible completed construction representation stop may enter one task-owned preparation repair under the unchanged scope and shared objective attempts; see [learning](LEARNING.md#bounded-representation-repair).

Prepared output types must preserve known obligations and permitted alternatives without imposing an unstated implementation choice. An obligation does not assert satisfaction. Independent output requirements receive separate coverage entries and cases relevant to that requirement. Re-preparation reviews all linked clauses and interfaces, including previously unreported output distinctions, under the same scope and bounded repair allowance. Literal references and typed cases remain structural checks, not proof of semantic completeness.

## Capacity claims and condition review

Current replies include nullable `capacity_candidate`: a bounded type-node table and interface list using the same header syntax as a plan, without bodies or publication authority. It is permitted only for a non-ready `resource_limit` assessment. The service measures that specific candidate with the existing type parser and finite preflight. It neither accepts provider arithmetic nor treats the candidate as a ready plan. Invalid headers remain preparation errors. Real computation exhaustion retains its ordinary diagnostics.

The diagnostic `assessment.capacity_assessment` uses `adm-capacity-assessment/1`. Its status is `unmeasured_representation` when no candidate is supplied, `capacity_exceeded_not_established` when the measured lower bound fits, or `candidate_lower_bound_exceeded` when that specific candidate exceeds remaining work. It includes local measurements only when available; no candidate or preflight proves semantic equivalence, total admission cost or impossibility of other representations. An assessment containing only resource claims has kind `representation_unresolved`; its terminal interaction status remains `unsupported` for workflow compatibility. The receiver's summary explains the limitation, and no additional call or publication follows automatically. Original provider assessments remain attributed in retained records.

Each independent input condition or exception has its own coverage entry. Function input mappings include `contrast: {input_paths, case_indices}` selecting two typed cases. The receiver checks that each listed declared path changes, all other arguments stay equal, and expected results differ. Other mappings use `contrast: null`. Paths cannot overlap or repeat. These additional preparation checks catch confounded or vacuous contrasts; they do not prove that every source clause was discovered or that the cases faithfully interpret it. Unknown applicability, actual observations and obligations remain distinct. Historical replies retain their captured schemas and checks.

## Checked examples and measured planning

Typed function examples are executed during private candidate validation before publication; see [capability quality](CAPABILITY_QUALITY.md). A locally measured oversized initial ready plan can use the [single shared repair allowance](LEARNING.md#measured-initial-representation-repair), charged to the original objective attempts. It does not change the algebraic checker, caller meaning, source provenance or admission policy. Historical tasks retain their captured stopping policy.

Initial representation repair keeps every existing case in per-condition order. The receiver records old/new case pairs; unchanged parameter carriers retain the same arguments and unchanged result carriers retain the same expected value, ignoring JSON whitespace. A changed carrier can require remapping, but this does not establish prose equivalence. A dropped case or changed answer on an unchanged carrier refuses the repair.
