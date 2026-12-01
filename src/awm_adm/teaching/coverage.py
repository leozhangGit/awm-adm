"""Non-authoritative condition mappings and finite contrast checks, outside the kernel."""

from typing import Literal

from pydantic import Field

from ..contracts import ClosedModel
from ..engine.data import encode
from ..engine.errors import ADMError, ResourceLimit, TypeMismatch
from ..wire import decode
from .diagnostics import PreparationError

PROFILE = "adm-condition-coverage/1"

# Only receiver-authored text and structural locations enter diagnostics.
REASONS = {
    "unknown_reference": "The mapping must refer to a proposed interface and an input linked to its child.",
    "unknown_material_reference": "The mapping must select exactly one material attached to its linked input.",
    "source_quote_mismatch": "The quote must occur exactly in the linked input or selected material.",
    "unknown_input_path": "The input path must identify a declared parameter or nested record field.",
    "unknown_dependency": "The dependency must name an accepted declaration.",
    "missing_input_mapping": "An input mapping needs a declared parameter or record path.",
    "missing_dependency_mapping": "A dependency mapping needs an accepted declaration reference.",
    "unsupported_case_kind": "Only function interfaces can have typed cases.",
    "missing_contrast_cases": "A function input mapping needs at least two distinct argument objects.",
    "invalid_case_json": "The case field must contain valid bounded JSON without duplicate keys.",
    "invalid_case_arguments": "The case inputs must be an object with exactly the declared parameter names.",
    "case_type_mismatch": "The case value is outside its declared parameter or result carrier.",
    "invalid_case_carrier": "The case's declared carrier is invalid or exceeds the finite type bounds.",
    "indistinguishable_cases": "Identical encoded arguments for the same function cannot require different results.",
    "missing_interface_coverage": "Every proposed interface needs at least one condition mapping.",
}


def failure(code, path, **location):
    error = PreparationError("condition_coverage", code)
    error.diagnostic.update(
        message=REASONS[code] + " This is a preparation error, not missing user evidence.",
        issues=[{"path": path, "code": code, **location}],
    )
    return error


def case_json(text, path):
    try:
        return decode(text.encode())
    except ValueError as error:
        raise failure("invalid_case_json", path) from error


def case_value(view, spec, value, budget, path, **location):
    try:
        view.validate_value(spec, value, budget=budget)
    except ResourceLimit:
        raise  # Resource exhaustion must remain inconclusive, not a format failure.
    except TypeMismatch as error:
        raise failure("case_type_mismatch", path, **location) from error
    except (ValueError, ADMError) as error:
        raise failure("invalid_case_carrier", path, **location) from error


class Case(ClosedModel):
    inputs_json: str = Field(min_length=2, max_length=4096)
    result_json: str = Field(min_length=1, max_length=4096)


class Condition(ClosedModel):
    symbol: str = Field(min_length=1, max_length=256)
    input_id: str = Field(min_length=1, max_length=128)
    material_id: str | None = Field(default=None, max_length=128)
    source_quote: str = Field(min_length=1, max_length=1024)
    condition: str = Field(min_length=1, max_length=1024)
    mapping: Literal["input", "accepted_dependency", "conditional_result", "unconditional"]
    input_paths: list[str] = Field(max_length=32)
    dependencies: list[str] = Field(max_length=32)
    result_meaning: str = Field(min_length=1, max_length=1024)
    cases: list[Case] = Field(max_length=8)


GUIDANCE = """
Return condition_coverage as a compact list for every proposed interface. Each
entry links symbol, input_id, nullable material_id and an exact short source_quote to one relevant
condition or exception, its mapping (input, accepted_dependency,
conditional_result, or genuinely unconditional), input_paths, dependencies,
result_meaning and cases. Account for all outcome-changing exceptions, not only
the main rule. input_paths are slash-separated parameter/record-field names;
dependencies name accepted declarations actually supplying the distinction.
For a quote from selected uploaded material, use its exact material_id; otherwise use null and quote the linked input text.
Do not invent observations or reinterpret observation provenance as adoption.
For function input mappings include at least two contrasting typed cases, each
with inputs_json (the complete parameter object) and result_json (one exact
result). Equal encoded inputs cannot require unequal results. Preserve unknown
as unknown; examples are proposed tests, not independent evidence or new owner
requirements. Cases for other declaration kinds are empty. For conditional_result
explain precisely the unresolved condition and each branch in result_meaning;
the returned obligation does not claim its condition is true. Do not use an
unconditional mapping to hide an exception. Labels alone do not define meanings.
Carry the same meanings into construction. References and case consistency are
locally checked, but completeness and source equivalence remain provider-proposed.
Separate independent output obligations into separate entries with relevant quotes
and result_meaning. When typed cases are supplied, they must exercise that entry's
obligation, not an unrelated clause. A result may encode a known requirement with
permitted alternatives rather than a chosen implementation or a satisfaction claim.
Facts and reaffirmation need no coverage entries. Never add executable fields to
this coverage metadata. Repair representations within preparation, not by changing
the user's intent or silently excluding required cases.
"""


def check(rows, plan, inputs, view, model, budget, *, materials=()):
    """Check literal bindings, typed examples and contradictory encoded cases only."""
    children = {s: c for c in plan["children"] for s in c["interfaces"]}
    supplied = {i["id"]: i["text"] for i in inputs}
    seen, examples = set(), {}
    for row_index, row in enumerate(rows):
        budget.tick()
        path = ["condition_coverage", row_index]
        symbol = row["symbol"]
        child = children.get(symbol)
        if not child or row["input_id"] not in child["input_ids"]:
            field = "symbol" if not child else "input_id"
            raise failure("unknown_reference", [*path, field])
        source_text = supplied.get(row["input_id"], "")
        if row.get("material_id"):
            owner = next(i for i in inputs if i["id"] == row["input_id"])
            linked = {"upload_" + a["id"] for a in owner.get("attachments", [])}
            matches = [m for m in materials if m.get("material_id") == row["material_id"]]
            if row["material_id"] not in linked or len(matches) != 1:
                raise failure("unknown_material_reference", [*path, "material_id"])
            source_text = matches[0]["content"]
        if row["source_quote"] not in source_text:
            raise failure("source_quote_mismatch", [*path, "source_quote"])
        header = child["interfaces"][symbol]
        seen.add(symbol)
        for path_index, input_path in enumerate(row["input_paths"]):
            parts = input_path.split("/")
            spec = header.get("params", {}).get(parts[0])
            if spec is None:
                raise failure("unknown_input_path", [*path, "input_paths", path_index])
            carrier = view.parse(spec)
            for part in parts[1:]:
                carrier = dict(carrier.parts).get(part) if carrier.kind == "record" else None
                if carrier is None:
                    raise failure("unknown_input_path", [*path, "input_paths", path_index])
        for dependency_index, dependency in enumerate(row["dependencies"]):
            if dependency not in model.index:
                raise failure("unknown_dependency", [*path, "dependencies", dependency_index])
        if row["mapping"] == "input" and not row["input_paths"]:
            raise failure("missing_input_mapping", [*path, "input_paths"])
        if row["mapping"] == "accepted_dependency" and not row["dependencies"]:
            raise failure("missing_dependency_mapping", [*path, "dependencies"])
        if header["kind"] != "function" and row["cases"]:
            raise failure("unsupported_case_kind", [*path, "cases"])
        if header["kind"] == "function" and row["mapping"] == "input" and len(row["cases"]) < 2:
            raise failure("missing_contrast_cases", [*path, "cases"])
        distinct = set()
        for case_index, case in enumerate(row["cases"]):
            budget.tick()
            case_path = [*path, "cases", case_index]
            args = case_json(case["inputs_json"], [*case_path, "inputs_json"])
            result = case_json(case["result_json"], [*case_path, "result_json"])
            params = header["params"]
            if type(args) is not dict or set(args) != set(params):
                raise failure("invalid_case_arguments", [*case_path, "inputs_json"])
            # A parameter object is an invocation, not a new record carrier.
            # Keep real carrier bounds; aggregate input work is checked separately.
            for parameter_index, (name, spec) in enumerate(params.items()):
                case_value(
                    view,
                    spec,
                    args[name],
                    budget,
                    [*case_path, "inputs_json"],
                    parameter_index=parameter_index,
                )
            case_value(view, header["returns"], result, budget, [*case_path, "result_json"])
            distinct.add(encode(args))
            identity = (symbol, encode(args))
            if identity in examples and examples[identity][0] != encode(result):
                raise failure(
                    "indistinguishable_cases",
                    [*case_path, "result_json"],
                    related_path=examples[identity][1],
                )
            examples.setdefault(identity, (encode(result), [*case_path, "result_json"]))
        if row["mapping"] == "input" and header["kind"] == "function" and len(distinct) < 2:
            raise failure("missing_contrast_cases", [*path, "cases"])
    if seen != set(children):
        missing = next(
            ["plan", "children", ci, "interfaces", si]
            for ci, child in enumerate(plan["children"])
            for si, symbol in enumerate(child["interfaces"])
            if symbol not in seen
        )
        raise failure("missing_interface_coverage", ["condition_coverage"], interface_path=missing)
    return {
        "profile": PROFILE,
        "authority": "provider_proposed",
        "semantic_scope_verified": False,
        "checks": "literal_references_typed_cases_and_consistency",
        "conditions": rows,
    }
