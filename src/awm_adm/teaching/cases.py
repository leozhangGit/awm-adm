"""Receiver-owned task examples: an additional service gate, never owner policy."""

from ..engine.artifacts import digest
from ..engine.data import MAX_BYTES, encode
from ..engine.errors import InvalidIR, ResourceLimit
from ..wire import decode
from .case_models import TaskCaseCheck, TaskCases

PROFILE = "adm-task-cases/1"
CHECK_PROFILE = "adm-task-case-check/1"


def capture(coverage):
    cases = {}
    rows = (coverage or {}).get("conditions", [])
    if len(rows) > 256:
        raise InvalidIR("Task condition count exceeds its bound")
    for ri, row in enumerate(rows):
        if len(row["cases"]) > 8:
            raise InvalidIR("Task example count exceeds its bound")
        for ci, case in enumerate(row["cases"]):
            if max(len(case["inputs_json"]), len(case["result_json"])) > 4096:
                raise InvalidIR("Task example exceeds its bound")
            args, expected = decode(case["inputs_json"].encode()), decode(case["result_json"].encode())
            key = digest(encode([row["symbol"], args]))
            item = cases.setdefault(
                key, {"symbol": row["symbol"], "inputs": args, "expected": expected, "conditions": []}
            )
            if encode(item["expected"]) != encode(expected):
                raise InvalidIR("Task examples require conflicting results")
            item["conditions"].append([ri, ci])
    body = {
        "profile": PROFILE,
        "authority": "provider_proposed_examples",
        "coverage_digest": digest(encode(coverage)),
        "cases": list(cases.values()),
    }
    raw = encode(body)
    if len(raw) > MAX_BYTES:
        raise ResourceLimit("Captured task examples exceed the evidence artifact bound")
    return TaskCases.model_validate({**body, "digest": digest(raw)}).model_dump()


def verify(suite, coverage):
    # Python equality conflates True/1 and False/0; task contracts do not.
    if encode(suite) != encode(capture(coverage)):
        raise InvalidIR("Task examples differ from the captured condition coverage")


def closure(model, symbols, budget):
    selected = set(symbols)
    for symbol in symbols:
        budget.tick()
        for dependency in model.dependencies(symbol, transitive=True):
            budget.tick()
            selected.add(dependency)
    budget.tick(len(selected))
    return {s: model.declaration_digest(s) for s in sorted(selected)}


def execute(model, suite, coverage, context, budget):
    verify(suite, coverage)
    start = budget.used
    results, dependencies, failure = [], {}, None
    try:
        dependencies = closure(model, sorted({c["symbol"] for c in suite["cases"]}), budget)
        for index, case in enumerate(suite["cases"]):
            budget.tick()
            actual = model.call(case["symbol"], case["inputs"], budget=budget)["value"]
            encoded = encode(actual)
            passed = encoded == encode(case["expected"])
            shown = (
                actual
                if len(encoded) <= 4096
                else {"omitted": "actual_value_bytes", "digest": digest(encoded), "bytes": len(encoded)}
            )
            results.append({"index": index, "actual": shown, "passed": passed})
            if not passed:
                break
    except ResourceLimit as error:
        failure = error.as_dict()
    complete = failure is None and len(results) == len(suite["cases"])
    passed = complete and all(r["passed"] for r in results)
    return TaskCaseCheck.model_validate(
        {
            "profile": CHECK_PROFILE,
            "authority": "local_interpreter_examples",
            "suite_digest": suite["digest"],
            "theory_root": model.version,
            "dependencies": dependencies,
            "prior_context": context,
            "status": "inconclusive"
            if failure
            else "passed"
            if passed and results
            else "not_applicable"
            if passed
            else "mismatch",
            "complete": complete,
            "executed": len(results),
            "total": len(suite["cases"]),
            "results": results,
            "work": budget.used - start,
            "error": failure,
            "semantic_scope_verified": False,
            "external_truth": "not_established",
        }
    ).model_dump()


def mismatch(record, suite):
    failed = next(r for r in record["results"] if not r["passed"])
    case = suite["cases"][failed["index"]]
    return {
        "code": "task_case_mismatch",
        "message": "The checked candidate disagrees with a captured task example.",
        "context": {
            "suite_digest": suite["digest"],
            "case_index": failed["index"],
            "symbol": case["symbol"],
            "inputs": case["inputs"],
            "expected": case["expected"],
            "actual": failed["actual"],
            "authority": "local_interpreter_examples",
            "semantic_scope_verified": False,
        },
    }
