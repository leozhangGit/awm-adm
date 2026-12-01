"""Exact provider wires. Model IDs never select guidance, grammar or checks."""

from ..engine.artifacts import digest
from ..engine.data import encode
from ..engine.provider_prompt import (
    CONSTRUCTION_INSTRUCTIONS,
    CONSTRUCTION_PROMPT_VERSION,
    INSTRUCTIONS,
    PROMPT_VERSION,
)
from ..engine.provider_wire import ENCODING, encode_wire
from ..runtime.protocol import RuntimeFault
from .acquisition_format import response_schema

ENDPOINTS = {
    "openai": ("api.openai.com", "/v1/responses"),
    "anthropic": ("api.anthropic.com", "/v1/messages"),
}
ANTHROPIC_VERSION = "2026-10-21"

ATTEMPT_GUIDANCE = """
The receiver-owned learning_budget gives calls already used, the maximum calls,
and calls remaining INCLUDING this response. This is a ceiling, not a promise of
further attempts. Work toward the complete required candidate on every response.
Complete all outstanding required definitions when supported by the supplied
meaning and evidence and feasible within the response bounds; do not deliberately
leave supported definitions for later merely because partial drafts are allowed.
When one call remains, no further acquisition attempt is available. Preserve
correct definitions already in the private draft, repair checked errors, and supply
the outstanding definitions together where feasible. Never fill gaps with guessed
behavior, placeholders or weaker rules to appear complete. Report genuinely missing
evidence explicitly. A summary is not executable knowledge; partial drafts remain
unaccepted. Budgets do not relax validation, provenance or admission requirements.
"""

REPAIR_GUIDANCE = """
Repair feedback separates checked local errors from untrusted prior output.
Use feedback.error for the checked failure and its missing_symbols,
missing_dependencies or counterexample context. The construction view supplies
the current private definitions and outstanding symbols. draft_incomplete means
the listed definitions/dependencies are still needed; it does not imply an
unreported counterexample or a failed validation of every retained definition.
An output_excerpt marked excerpt_truncated is optional historical provider text,
not missing source evidence. Do not request that excerpt merely because it was
shortened. Continue from the supplied task, private draft and checked feedback
when those support the requested definitions. Never guess missing domain facts.
Use needs_evidence only for genuinely missing domain/source facts or premises.
If necessary receiver-owned repair information is missing or inconsistent, return
needs_repair_context with a concise summary instead; do not ask the user to supply
internal diagnostics. This stop response contains no executable changes and
does not authorize a retry or expansion of scope, budgets or validation rules.
"""

CONSTRUCTION_GUIDANCE = """
One requested operation may be composed from connected functions. Reuse prepared
component interfaces and respect acquisition_contract.allowed_helpers: a list
permits only those names; null retains bounded exploration under that contract.
For tasks marked awm-adm-teach-construction/1, optional helpers must be fresh pure
functions and cannot overwrite accepted definitions. Other direct contracts retain
their explicitly permitted concepts and replacement scope.
In a construction response, a helper has a complete declaration in declarations;
known executable slots use definitions. In a complete-proposal response, include
all required declarations and helpers together in declarations.
All helpers count toward max_declarations and the existing byte/work limits and
must support a requested definition. Do not fill unused helper slots. They are
accepted declarations with the same source/intent provenance, not hidden ephemeral
code. A model helper does not assert that a same-named function exists in the source.
Do not introduce unrelated assumptions.
Preserve shared invocation inputs, branch/error precedence, unknowns and the
requested result. Prose invariants do not narrow independently typed inputs. Use
the prepared valid-state representation or compute its model-level scope guard
from the same inputs. Never treat an out-of-scope result as an observed application
error or ordinary success. If the frozen interface admits excluded inputs without
a faithful result boundary, report the representation concern without inventing
behavior or claiming that the local checker independently proved your diagnosis. Do not weaken meaning to shorten an expression or claim a
provider's decomposition is independently verified source truth. All components
remain private until the complete candidate passes unchanged local admission.
If you cannot construct the fixed representation with the permitted components,
return needs_replanning with a concise explanation of the necessary representation
change, rather than repeating an empty draft or requesting nonexistent source
facts. This is a provider-reported difficulty, not proof of impossibility. The
stop does not change the interface, authorize new calls or resume another draft.

For a representation stop, identify the first blocking distinction using
representation_issue: affected_symbol from the fixed interfaces, input_id from
owner_inputs, source_condition as an exact short quote from that input,
missing_distinction and suggested_change. Use null for unavailable references or
for the whole issue when the concern is not specific; never fabricate a quotation
or identifier. This is diagnostic provider text, not checked evidence. Report which
condition cannot be distinguished by the existing inputs or faithfully retained in
the result. Condition coverage is provider-proposed metadata, not independent evidence or
permission to alter a contract. Follow its explicit conditional output meanings;
unknown conditions may remain conditional obligations rather than false decisions.
Check the retained typed contrast cases against any proposed body, preserving the
original sources and full scope. Do not claim semantic completeness from the local
reference/case checks. A representation diagnostic may return to bounded preparation
under the receiver's policy, but never change fixed interfaces yourself.
Helpers cannot recover missing state. Do not overload unrelated inputs,
drop required exceptions, assume unknown is false or hide required cases behind
out_of_scope. A typed conditional result must retain the condition without claiming
it holds. In complete-proposal responses, representation_issue must be null unless
status is needs_replanning. No representation report can contain executable changes.

Preserve typed requirements and permitted alternatives without choosing an unstated
implementation. A returned obligation is not an observation that it is satisfied.
If the frozen result type cannot retain a known relationship or alternative,
report that output distinction rather than inventing a concrete choice or returning
unknown for the known requirement. Review each independent coverage entry against
its own meaning and cases, not just the most recent diagnostic.

Every helper's full finite input domain is checked at admission, not only its actual
call sites. Keep fixed internal data inside the helper instead of exposing a general
parameter for a constant set or table. Consider the sum of input products and
membership work across required definitions AND helpers. helper_capacity_exceeded
is checked structural feedback about the proposed private interfaces, not missing
source evidence. Replace or discard an excessive helper within the same contract,
preserving connected behavior and dependencies. The rejected update was not retained;
use the supplied current draft. Never increase limits or drop meaning to fit.
"""


def specification(context=None, *, construction=True, connection_test=False):
    if connection_test:
        return {
            "instructions": 'Return the JSON object {"ok":true}. This is a bounded connection check.',
            "schema": {
                "type": "object",
                "properties": {"ok": {"type": "boolean"}},
                "required": ["ok"],
                "additionalProperties": False,
            },
            "context": {},
            "name": "adm_connection_test",
            "prompt_version": "connection-test/1",
        }
    contract = context["task"]["acquisition_contract"]
    attempts = "learning_budget" in context
    cases = context["task"].get("task_cases") is not None
    return {
        "instructions": (CONSTRUCTION_INSTRUCTIONS if construction else INSTRUCTIONS)
        + (ATTEMPT_GUIDANCE if attempts else "")
        + REPAIR_GUIDANCE
        + CONSTRUCTION_GUIDANCE
        + (
            "\nThe receiver-owned task_cases suite is immutable. A complete candidate must execute every captured example with exactly its expected typed result before publication. task_case_mismatch is checked feedback; repair the body while preserving the fixed interface and meaning. Do not remove, rewrite or overfit the examples. Passing them is not proof of source fidelity or real-world truth.\n"
            if cases
            else ""
        ),
        "schema": response_schema(contract, construction=construction),
        "context": context,
        "name": "adm_construction_v1" if construction else "adm_candidate_v2",
        "prompt_version": (CONSTRUCTION_PROMPT_VERSION if construction else PROMPT_VERSION)
        + ("/attempt-budget-1" if attempts else "")
        + "/repair-feedback-1/construction-scope-1/input-domain-1/condition-coverage-3/helper-feasibility-1"
        + ("/task-cases-1" if cases else ""),
    }


def make_wire(configuration, spec, max_output_tokens):
    required = {"json_schema"} | ({"recursive_refs"} if "$defs" in spec["schema"] else set())
    if not required.issubset(configuration["capabilities"]):
        raise RuntimeFault("unsupported", "Connection lacks the required structured-output capabilities")
    provider, model = configuration["provider"], configuration["model"]
    content = encode(spec["context"]).decode()
    if provider in ("openai", "recorded"):
        body = {
            "model": model,
            "instructions": spec["instructions"],
            "input": [{"role": "user", "content": content}],
            "text": {
                "format": {
                    "type": "json_schema",
                    "name": spec["name"],
                    "strict": True,
                    "schema": spec["schema"],
                }
            },
            "store": False,
            "stream": False,
            "max_output_tokens": max_output_tokens,
            "service_tier": "default",
        }
    elif provider == "anthropic":
        body = {
            "model": model,
            "system": spec["instructions"],
            "messages": [{"role": "user", "content": content}],
            "output_config": {"format": {"type": "json_schema", "schema": spec["schema"]}},
            "max_tokens": max_output_tokens,
            "stream": False,
        }
    else:
        raise RuntimeFault("unsupported", "Unsupported provider")
    raw = encode_wire(body)
    # UTF-8 wire bytes plus framing/structured-output overhead is a conservative
    # reservation estimate, not a formally verified provider tokenizer bound.
    return raw, len(raw) + 4096


def provenance(spec, raw):
    return {
        "prompt_version": spec["prompt_version"],
        "prompt_hash": digest(spec["instructions"].encode()),
        "schema_hash": digest(encode(spec["schema"])),
        "schema_wire_hash": digest(encode_wire(spec["schema"])),
        "request_encoding": ENCODING,
        "request_hash": digest(raw),
    }
