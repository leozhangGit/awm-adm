# Workflow outcomes and continuation

Direct Ask/Teach responses include optional `workflow_outcome` with profile `adm-workflow-outcome/1`. It is a deterministic projection of durable work, local result, publication and provider-dispatch records. Existing statuses, receipts, result bindings and detailed routes retain their meaning. Older clients can ignore the field; the bundled plugin accepts its absence and omits malformed/oversized optional metadata without masking the original result.

| Field | Meaning |
| --- | --- |
| `authority` | `service_records`; narration cannot change this summary. |
| `interaction_id`, `model_id` | Exact retained workflow and model. |
| `status`, `stage`, `code`, `finding_authority` | Current workflow state and attributed diagnostic; detailed findings retain their original authority. |
| `checked_result_id` | Local result identity when available, independent of narration success. |
| `publication` | Up to 32 exact accepted objective/receipt/revision references. |
| `publication_count`, `publication_complete` | Total references and whether the displayed list is complete; absence of a truncated entry is not rejection. |
| `objectives` | Counts of retained execution steps: total, accepted, unresolved and unattempted. Before preparation creates steps, these counts are zero. |
| `dispatch` | Root-scoped reserved, dispatched/finished, unknown and pending calls; incomplete historical accounting is explicitly marked. These are dispatch records, not financial charges. |
| `continuation` | Read current work, answer its clarification, inspect unfinished objectives before a fresh request, reconcile unknown dispatch, or no continuation. This is guidance, not authority. |
| `automatic_retry` | Always false. An uncertain dispatched call is never automatically repeated. |
| `detail_url` | Existing exact interaction resource for full retained information. |
| `assurance` | Publication requires exact receipts; examples, interpretations and supplied judgments have limited authority. |

A partial result preserves accepted siblings and leaves unresolved/unattempted objectives visible. Reaffirmation is an accepted provenance operation, not a claim that definitions changed. Same-key reads/replay do not dispatch new work. A deliberate fresh request still needs a fresh identity and current revision; continuation does not silently change mode, widen scope, refill attempts or waive validation.

An Ask result remains available when explanation generation fails. A task-case failure cannot appear as accepted knowledge. Unknown dispatch takes precedence over suggestions to submit again. Console and plugin show compact plain-language outcomes while exact [admission receipts](API.md) and [capability assurance](CAPABILITY_QUALITY.md) remain inspectable.

The exact additive contract is [workflow-outcome.schema.json](../contracts/workflow-outcome.schema.json). It adds no new endpoint, plugin tool, authentication control or routine approval step.
