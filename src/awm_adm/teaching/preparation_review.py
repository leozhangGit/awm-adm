"""Measured representation diagnostics and explicit contrast metadata, not admission."""

from ..engine.acquisition import validate_contract
from ..engine.data import encode
from .diagnostics import PreparationError
from .feasibility import check as check_size

GUIDANCE = """
Resource calculations belong to the receiver. For an unsupported resource_limit
assessment, supply capacity_candidate with bounded types and interfaces using the
same syntax as plan headers, describing the exact representation being considered.
It contains no executable bodies and grants no publication authority. Use null for
other assessments and ready plans. Do not put guessed arithmetic in place of these
headers. If no candidate can be specified, use null and say the representation is
unresolved, not that a locally checked limit was exceeded. A measured lower bound
within budget neither proves constructibility nor predicts total admission cost.

Each independent condition or exception needs its own condition_coverage entry,
even when several share a source quote. For every function input mapping supply
contrast with input_paths and two case_indices into that entry's cases. These two
cases must hold all other inputs equal, change each listed path, and have different
expected results. The paths must be declared in the entry's input_paths. Exercise
the specific condition named by this entry; changing another exception is not its
contrast. Distinguish an event/state from eligibility for an exception. Keep unknown
applicability distinct. Other mappings use contrast null. Local checks establish
this structural contrast only; no test or provider review proves prose completeness.

Use branch-specific finite input variants and connected components with explicit
shared-input mappings when a broad Cartesian signature mixes unrelated concerns.
Keep every required branch, interaction and exception, including overlaps and
unknowns. Tagged variants may remove irrelevant combinations, never requested
cases. Returning conditional obligations may retain unresolved applicability
without inventing observations. Helpers alone do not reduce an entry function's
input domain. Measure every component and preserve atomic publication.
"""


def measure(headers, model, budget):
    from .compute import Headers

    view = Headers(model, headers, budget)
    try:
        result = check_size({"children": [{"interfaces": headers}]}, view, budget)
    except PreparationError as error:
        if error.diagnostic["code"] != "representation_capacity_exceeded":
            raise
        result = error.diagnostic["checked_capacity"]
    symbols = list(headers)
    for entry in result["largest_interfaces"]:
        entry["symbol"] = symbols[entry["path"][-1]]
    return result


def capacity_assessment(candidate, value, model, budget):
    from .provider_format import local_plan

    limits = value["unsupported_capabilities"]
    resource = any(item["kind"] == "resource_limit" for item in limits)
    if candidate is not None and (not resource or value["plan"] is not None):
        raise PreparationError("assessment", "unexpected_capacity_candidate")
    if not resource:
        return None
    result = {
        "profile": "adm-capacity-assessment/1",
        "authority": "local_structural_check" if candidate is not None else "provider_report_not_verified",
        "status": "unmeasured_representation",
        "checked_capacity": None,
        "semantic_scope_verified": False,
        "full_validation_required": True,
        "automatic_retry": False,
    }
    if candidate is not None:
        plan = local_plan(
            {
                "kind": "capability",
                "summary": "Capacity measurement only",
                "types": candidate["types"],
                "children": [{"interfaces": candidate["interfaces"]}],
                "aliases": [],
                "parameters": [],
                "value_aliases": [],
                "requirements_json": None,
            },
            budget,
        )
        headers = plan["children"][0]["interfaces"]
        validate_contract(
            {
                "profile": "adm-acquisition/1",
                "required_symbols": list(headers),
                "interfaces": headers,
                "allowed_helpers": [],
                "allowed_retractions": [],
                "max_declarations": 32,
                "max_bytes": 131072,
            }
        )
        checked = measure(headers, model, budget)
        result.update(
            checked_capacity=checked,
            status="candidate_lower_bound_exceeded"
            if checked["validation_work_lower_bound"] > checked["available_validation_work"]
            else "capacity_exceeded_not_established",
        )
    return result


def contrast_failure(index, code):
    error = PreparationError("condition_coverage", code)
    error.diagnostic.update(
        message="Each input condition needs its own typed contrast: vary only its named paths, "
        "hold other inputs equal and give different expected results. This is a preparation error, "
        "not missing user evidence or proof of semantic completeness.",
        issues=[{"path": ["condition_coverage", index, "contrast"], "code": code}],
    )
    return error


def check_contrasts(rows, plan, budget):
    from .coverage import case_json

    headers = {s: h for c in plan["children"] for s, h in c["interfaces"].items()}
    for index, row in enumerate(rows):
        budget.tick()
        contrast = row["contrast"]
        needed = row["mapping"] == "input" and headers[row["symbol"]]["kind"] == "function"
        if not needed:
            if contrast is not None:
                raise contrast_failure(index, "unexpected_contrast")
            continue
        if contrast is None:
            raise contrast_failure(index, "missing_condition_contrast")
        paths, indices = contrast["input_paths"], contrast["case_indices"]
        if (
            len(set(paths)) != len(paths)
            or not set(paths) <= set(row["input_paths"])
            or len(indices) != 2
            or indices[0] == indices[1]
            or any(type(i) is not int or i < 0 or i >= len(row["cases"]) for i in indices)
        ):
            raise contrast_failure(index, "invalid_condition_contrast")
        # Paths already passed the ordinary declared-carrier path checks. Forbid
        # overlapping parent/child paths so each declared variation is meaningful.
        if any(a != b and b.startswith(a + "/") for a in paths for b in paths):
            raise contrast_failure(index, "overlapping_contrast_paths")
        cases = [row["cases"][i] for i in indices]
        args = [case_json(c["inputs_json"], ["condition_coverage", index, "contrast"]) for c in cases]
        for path in paths:
            nodes = args
            parts = path.split("/")
            for part in parts[:-1]:
                nodes = [node[part] for node in nodes]
            if encode(nodes[0][parts[-1]]) == encode(nodes[1][parts[-1]]):
                raise contrast_failure(index, "unchanged_contrast_path")
            for node in nodes:
                node[parts[-1]] = None
        if encode(args[0]) != encode(args[1]):
            raise contrast_failure(index, "unrelated_contrast_variation")
        values = [case_json(c["result_json"], ["condition_coverage", index, "contrast"]) for c in cases]
        if encode(values[0]) == encode(values[1]):
            raise contrast_failure(index, "unchanged_contrast_result")
