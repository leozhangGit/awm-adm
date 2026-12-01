# AWM-ADM for Codex

Maintain checked project knowledge through the local AWM-ADM service. Say **“Use AWM-ADM for this project”**, then work normally: Codex can teach adopted rules and decisions, recall accepted knowledge and check supported consequences. This plugin ships with AWM-ADM 0.5.0 and uses the same release version.

The console and API run at `http://127.0.0.1:9527/` without login or a service API key. Enable the provider once in the service's Connections page for Ask/Teach. Provider credentials stay in the service. There is no plugin spending/session setup.

Ask can recall relevant accepted evidence without a storage-time window, retaining units, subject scope and attribution. Teach guidance keeps subject knowledge separate from source-inspection metadata. A saved calculation is prior work; it is not a new model derivation. No additional native tool or setup is needed; the service provides the read path.

Work results preserve service `failure_code` and bounded `failure_diagnostics`. An `input_capacity_exceeded` child diagnostic reports the required and available conservative input reservations and whether that specific call was sent. Explain it as a request-capacity stop, not a knowledge conflict or proof that the requested rule cannot be modeled. Retained work reads never retry teaching; a new attempt is a separate user-directed submission.

Capacity refusals, oversized whole-model responses and stale page cursors retain their service error categories with fixed readable explanations. They do not mean that the model is empty or inconsistent, and the connector does not retry them automatically or expose raw server exception text.

## Install

Requires the local AWM-ADM service, Python **3.13**, uv **0.13.7**, and Codex with native plugin support. The connector is a separate locked Python package; it does not import service internals. From the AWM-ADM repository root:

```sh
python3 codex-plugin/setup.py marketplace
codex plugin marketplace add .
codex plugin add awm-adm@awm-adm-local --json
```

The setup helper creates only `.agents/plugins/marketplace.json`; it refuses a different existing catalog. The native installer reports the installed package directory. Prepare that copy's runtime, replacing the example path below with the returned path:

```sh
python3 codex-plugin/setup.py runtime --installed /absolute/installed/plugin/path
```

This uses the lock file and installs non-editably into the installed package's `.venv`, independent of any active project environment or `UV_PROJECT_ENVIRONMENT` setting. It refuses unrelated package directories and recreates a copied virtual environment whose Python prefix points elsewhere. Initial dependency installation needs internet or a warmed uv cache. Nothing installs during a tool invocation. Keep the source checkout until the local marketplace is removed.

Start a fresh project chat; restart Codex if it still has the previous tool registry. Ask **“Check AWM-ADM for this project.”** Native tool availability is separate from skill visibility. The first **“Use AWM-ADM for this project”** creates an empty backward-mode model named after the selected project. No project means a reminder to select one, with no service/model/provider work.

## Work naturally

- “Remember that exports must retain the original identifiers.” Codex supplies useful scope and meaning through Teach, asking when something essential is unclear.
- “Would this proposed change fit our existing rule?” Ask interprets the question, executes supported reasoning locally and explains the result.
- “Switch to forward mode and replace that rule with this one.” This explicitly requests a mode change and a revision. All model checks still apply.
- “Return to backward mode.” Forward persists until you make this choice.

Backward mode learns compatible additions while preserving earlier conflicting content. Rejected replacement is not necessarily a logical contradiction. Unknown or unsupported answers remain gaps; an LLM explanation is never promoted to a checked answer. The plugin is best-effort assistance, not file monitoring or enforcement.

For a supported targeted correction, the service carries forward dependent definitions and checks the complete candidate again. A dependent declaration may receive a new stored identity even when its rule text is unchanged, because its dependency and evidence bindings changed. The [checked change report](https://github.com/leozhangGit/awm-adm/blob/main/docs/CHANGE_REPORTING.md) distinguishes changed definitions, preserved dependents, evidence updates and removals, with before/after meanings and publication bindings. Saved portions and unfinished work remain separate; incomplete reports are explicit. Preserving a definition does not preserve every conclusion it previously produced.

The project skill distinguishes adopted rules, sourced observations, explicitly adopted model premises and exploratory ideas. Fictional premises retain their model scope and are not presented as real-world facts; quotations, negations and hypotheticals are not relabeled to obtain acceptance. Users need no special wording or another approval for already clear intent. The skill prepares useful formalization, consults retained references across chats and follows work to completion or clarification. Codex manages identities and revisions; users need not write JSON or supply internal IDs. Direct attachment upload is not exposed; selected, relevant text can be taught through Codex, and the console supports attachments. The service owns source bookkeeping for pasted text and files. The connector preserves explicit reply links and returns bounded preparation diagnostics. A semantic clarification can be answered in conversation; an internal preparation failure should be diagnosed rather than repeatedly rephrased or presented as a missing mapping parameter. The service distinguishes missing information from a capability limit before learning: a missing date, unit, entity or bound can produce `needs_input` with a focused question, while an unsupported operation remains `unsupported`. Follow that question with the existing reply link; do not invent missing values or describe a missing-input question as a permanent model limitation. The service retains a structured provider-proposed assessment for diagnostics, without changing plugin tools or authority.

Teach can retain mixed instant observations, uncertain occurrences, interval validity, period values and attributed reports in one ADM. Ask preserves their distinct meaning and units through the service; plugin tool signatures stay the same. Unsupported partial interval revisions preserve accepted coverage and are reported without automatic rephrasing or retries.

Before passing a missing-fact question to you, Codex checks relevant project material and researches cited or authoritative sources with its available tools. It carries supported content and references into the existing Teach clarification, labels derived answers with their premises and assumptions, and preserves source attribution, precision and uncertainty. It still asks when evidence is unavailable or conflicting, or when a decision about intent, scope or representation belongs to you. Research remains within the requested task; it does not change modes, retry uncertain calls or turn an Ask into teaching. This is skill guidance for Codex, not a web-fetching capability added to the service or a guarantee of source truth.

Recalling an accepted definition through `adm_work` needs no provider call. A new natural-language Ask uses the service's interpretation and explanation workflow. Starting another chat reuses the project binding; it does not create another model or relearn the saved knowledge.

## Tools and state

| Tool | Purpose |
| --- | --- |
| `adm_status` | Read readiness and the selected project's binding. |
| `adm_project` | Create/reuse the project model, or explicitly bind a user-selected model. |
| `adm_ask` | Submit a question or a known Ask continuation. |
| `adm_teach` | Teach adopted knowledge or reply to a known Teach clarification. |
| `adm_work` | Follow/cancel retained work, recall references or search accepted knowledge. |
| `adm_set_mode` | Apply an explicit user-directed forward/backward change. |

Private bindings and work journals live under `~/.local/share/awm-adm-codex/`, outside the repository, with private file permissions. They contain selected text, model references and results, never provider keys. Canonical project paths plus filesystem identity distinguish projects; names do not. Renames/recreated directories may require explicit rebinding. Preserve journals during recovery: deleting one can lose the identity of work whose acknowledgement was interrupted. A copied service backup can retain the same installation identity; this is local target checking, not remote authentication.

If model creation fails, status reports that failure and retains its original operation. After fixing the cause, say “Try creating this project's model again.” Codex uses `adm_project(retry_creation=...)` with the failed operation's reference only when the service confirms that no model was allocated. The old receipt is preserved, and repeated recovery of that retry creates at most one new model. Pending or uncertain work is reconciled under its existing identity; no retry loop runs in the background.

The private SQLite journal has a 1 GiB storage bound per project, indexed history and bounded recent reads. Existing JSON journals migrate with exact bindings and operation identities preserved; completed history no longer fills a 1,024-intent limit. On a capacity/corruption error, preserve the journal and resolve pending work before deliberate cleanup. Never discard uncertain intents to force a retry. Service history remains in the console/API. Uninstalling the plugin leaves models and these journals intact.

Only loopback HTTP is accepted; redirects, off-host resolution, proxy environment settings and cookies are not used. The default is fixed at port 9527. An intentional alternate loopback deployment must set `AWM_ADM_URL` for the plugin process and coordinate the service configuration. There is no fallback to port 8080. The plugin does not expose generic HTTP, provider configuration, deletion, snapshots, requirements or raw candidate admission. Local service access itself is trusted; tool scope is not a credential security boundary.

## Verify and uninstall

From `codex-plugin/`:

```sh
uv sync --locked --no-editable
.venv/bin/python -I -m unittest discover -s tests -v
```

These checks use synthetic service responses and the real MCP stdio protocol; no provider key is used. The service's integration tests additionally run real Ask/Teach orchestration, local validation and admission with recorded providers. A successful offline test does not establish live acquisition reliability.

```sh
codex plugin remove awm-adm@awm-adm-local
codex plugin marketplace remove awm-adm-local
```

These commands target only this plugin and marketplace. Remove the generated `.agents/plugins/marketplace.json` only if it still matches this package's catalog. Do not remove other Codex configuration, shared caches or the service's data. Reinstallation can reuse the preserved private binding.

## Preparation failures

Native Ask/Teach/work outcomes include optional `preparation_assessment`, preserving the service's classification, information gaps and capacity assessment with their original authority labels. In particular, `representation_unresolved` can accompany terminal `unsupported`; a provider report, a locally measured candidate lower bound and a proven result are different claims. This diagnostic never authorizes retry, publication or a settings change. Historical outcomes may omit it. The connector forwards the known assessment envelope within a 64 KiB UTF-8 JSON bound; an invalid or oversized envelope is explicitly marked by `preparation_assessment_omitted` (`invalid_format` or `size_limit`) while the retained outcome and service summary remain available.


Invalid generated plan fields report `invalid_preparation`. Length/count diagnostics include the sanitized field path, actual length, allowed minimum/maximum and character/item unit. The connector preserves these details through `adm_work`; it does not truncate supplied knowledge, rephrase automatically or ask the user to repair service-internal fields. Preparation uses concise child objectives while acquisition receives the linked original teaching inputs separately. An objective-format failure is distinct from an unsupported capability or a model conflict.

The service shares one call policy across Ask, Teach and their stages: 256,000 conservative input units, 32,768 output tokens and six minutes per call by default. Aggregate deadlines derive from permitted calls. It reports specific failures through the existing `failure_code`, `failure_diagnostics` and summary fields. A timed-out call does not imply that the connection was disabled or that the model rejected the supplied knowledge. The connector preserves the dispatch identity, recorded timing and usage uncertainty without retrying. Polling or identical resubmission retrieves the same work; an explicit new attempt is separate work. Plugin tool signatures and installation do not change for this service behavior.

Source-processing failures include structured child reasons in the retained work result. Distinguish empty extraction, incomplete evidence, queue expiry and an uncertain provider timeout; skipped language setup is a consequence of unfinished learning. Polling does not retry a call. The service carries selected clarification material through extraction and preserves its original provenance; clients need not concatenate source files or repeat the original request manually.

Accepted knowledge reads may include portable `teaching_intent` provenance alongside provider evidence. Preserve the original request scope and declared assurance; provider generation is separate from adoption, and caller intent is not authenticated human review. The plugin's ordinary tools require no additional intent fields or setup. Large models retain bounded working sets and explicit resource limits; do not promise exhaustive codebase consistency from one Ask.

Teach can [reaffirm an accepted rule](../docs/REAFFIRMATION.md) unchanged through ordinary language. The service checks exact reuse and records the linked intent without an acquisition call. Report reaffirmation separately from newly learned rules; evidence/revision can advance while definitions remain unchanged. Requests that change meaning remain ordinary corrections.

Capacity failures retain the operation outcome and report safe required/allowed figures for teaching inputs and linked messages. Review service Settings or agree on a narrower scope; do not drop facts, relabel source intent, split without preserving relationships, or retry automatically. Teach supports up to eight linked inputs and 128 KiB encoded retained input, within the service’s captured Settings and complete provider-call budget.

Learning attempt limits are configured once in the service Settings. The connector preserves precise call/token exhaustion diagnostics and unfinished-definition counts. Exhaustion is neither an unsupported-capability verdict nor permission to retry or change settings automatically; accepted knowledge and prior receipts remain available.

Internal repair diagnostics (`repair_context_capacity_exceeded`, `repair_context_unavailable`, `repair_context_requested`) are separate from `needs_evidence`. Preserve their scope and whether a call was dispatched; do not ask the user for additional repository facts merely because the service or provider lacks internal repair information. The original provider report remains fallible, and reading these failures never resubmits the work.

When describing a connected decision, preserve its shared inputs and ordered outcomes without requiring a single inline implementation. ADM may prepare component functions and scoped helpers in one atomic objective. `representation_revision_requested` is a provider-reported construction difficulty; `no_progress` is a checked lack of further progress, with diagnostic scope and any provider explanation retained separately. Neither establishes missing repository facts or an unsupported algebraic capability. Preserve observations as observations. A fresh Teach begins new preparation and does not resume a prior private draft; do not silently split, weaken, rephrase or resubmit a failed objective.

Input invariants must survive formalization: independent parameters admit their full Cartesian product. Keep exclusions model-relative and preserve shared-input semantics; an out-of-scope result is not a claim that the application throws an error. `representation_capacity_exceeded` is a locally checked lower-bound size failure before construction, distinct from provider-reported `representation_revision_requested`. Report the diagnostic and unresolved work; do not silently raise limits, drop assumptions or resubmit. A successful preflight does not prove semantic fidelity or full computational feasibility.

A local admission `resource_exhausted` diagnostic is a checking-capacity failure, not a contradiction, missing evidence or provider timeout. Inspect its effective work/time limits, phase, symbol and completed-input count when present. Preparation also exposes a lower bound including argument validation, not just input combinations. Preserve accepted earlier objectives and report the remaining scope as unresolved. Review a smaller meaning-preserving representation; do not silently raise limits or retry. Historical diagnostics may lack these fields.

Representation diagnostics may identify an affected interface, a source-input quotation, a missing distinction and a suggested change under `provider_report.representation_issue`. Preserve the report's unverified authority, truncation markers and literal-reference checks. A matching quote is not proof of semantic adequacy. Explain the missing distinction without asking the user to invent observations, drop an exception or design an internal signature when their intended rule is already clear. Keep accepted knowledge and the stopped request; a revised representation requires fresh preparation within the authorized scope, not an automatic retry.

The service may repair one eligible unfinished representation inside its original task budget. Keep polling the same interaction; no extra Teach submission or plugin setting is needed. Source intent and accepted children remain intact. A terminal `representation_revision_requested` still means unresolved work and does not authorize a client retry. Task details retain the original episode and separate repair outcome; provider interpretations remain fallible.

## Capability meaning and retained outcomes

The plugin preserves optional `workflow_outcome` metadata: exact publication references, partial objectives and unknown provider dispatch remain distinct from explanation prose. Older services may omit it. Capability descriptions help discovery and explain scope; saved obligations, caller-supplied judgments and historical example checks do not establish real-world satisfaction. No additional tool, setup or automatic retry is introduced. See [service capability assurance](../docs/CAPABILITY_QUALITY.md) and [workflow outcomes](../docs/WORKFLOW_OUTCOMES.md).
