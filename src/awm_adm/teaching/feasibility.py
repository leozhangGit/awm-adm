"""Cheap lower bounds on finite interface checking, never semantic validation."""

from ..capacity.policy import MAINTENANCE_WORK
from .diagnostics import PreparationError

LEGACY_PROFILE = "awm-adm-preparation-feasibility/1"
PROFILE = "awm-adm-preparation-feasibility/2"
PROFILES = {LEGACY_PROFILE, PROFILE}
MAX_COUNT = 9_007_199_254_740_991

GUIDANCE = """
Account for input invariants and preconditions before freezing interfaces. Plain
finite parameter types describe every combination of their values; prose alone
does not exclude invalid combinations or make correlated parameters independent.
Use a compact encoding of valid states, or an explicit guarded model-level
out-of-scope result when excluded inputs remain representable. An out-of-scope
result means the abstraction does not cover that input, not an observed application
exception, false claim, successful action or newly adopted requirement. Its guard
must be computed from the same supplied state, not an unrelated caller assertion.
Preserve source observations, model-only assumptions, unknowns and branch ordering.
Do not silently assign ordinary results to excluded inputs, weaken uniqueness or
other invariants, or invent application defaults to complete a definition.
This preparation profile supports plain finite carriers; do not request refinement
syntax or presentation synthesis. If an unresolved meaning choice is necessary,
ask for that choice rather than silently selecting a different modeled behavior.

The local checker enumerates finite input combinations. Consider the product of
ALL parameter sizes, state/action pairs, and the sum across required interfaces,
not only the size of each parameter. Large catalog/storage capacity is not an
allowance to enumerate equally large Cartesian products. Use only relevant inputs
and connected smaller components with explicit, meaning-preserving mappings from
the shared state. Merely moving an expression into helpers does not shrink the
required interface's input domain. Keep composition and atomic publication intact;
do not replace shared conditions with unrelated Boolean guesses or independent
claims. A local size preflight is a lower bound, not a constructibility proof or
verification of a source invariant. Full unchanged local validation still applies.
Each function input also requires argument membership checking, including nested
record, sum and vector components. The work lower bound includes that unavoidable
cost; parsing, function bodies, helper calls, owner requirements and publication
add further work. Passing the bound is not a prediction of successful admission.
Do not respond to a capacity failure by increasing limits, dropping obligations,
relabeling observations or splitting jointly required meaning into unrelated facts.
"""


def contract(task):
    """Disclosure ceiling only; the checker uses its actual remaining work."""
    profile = task.get("representation_profile")
    if profile not in PROFILES:
        return None
    maintenance = task.get("local_maintenance")
    ceiling = (
        maintenance.get("max_work", MAINTENANCE_WORK)
        if maintenance
        else task.get("request_limits", {}).get("max_work", 1_000_000)
    )
    return {
        "profile": profile,
        "validation_work_ceiling": ceiling,
        "measure": "finite_input_assignment_lower_bound"
        if profile == LEGACY_PROFILE
        else "finite_validation_work_lower_bound",
        "semantic_scope_verified": False,
        "supports_refinement_synthesis": False,
        "automatic_replanning": False,
    }


def _combine(counts, *, multiply):
    result, exact = (1 if multiply else 0), True
    for count, known in counts:
        result = result * count if multiply else result + count
        exact = exact and known and result <= MAX_COUNT
        result = min(result, MAX_COUNT)
    return result, exact


class Counter:
    def __init__(self, budget):
        self.budget, self.cache = budget, {}
        self.membership_cache = {}

    def size(self, t):
        self.budget.tick()
        if id(t) in self.cache:
            return self.cache[id(t)][1]
        if t.kind == "bool":
            count = (2, True)
        elif t.kind == "enum":
            count = (len(t.parts), True)
        elif t.kind == "int":
            n = t.parts[1] - t.parts[0] + 1
            count = (min(n, MAX_COUNT), n <= MAX_COUNT)
        elif t.kind in {"record", "sum"}:
            count = _combine((self.size(v) for _, v in t.parts), multiply=t.kind == "record")
        elif t.kind == "vector":
            count = _combine((self.size(t.parts[0]) for _ in range(t.parts[1])), multiply=True)
        else:
            # Headers already refuses unsupported preparation carriers. Never
            # approximate a refinement or pretend a syntax error is capacity.
            raise PreparationError("types", "invalid_value")
        self.cache[id(t)] = (t, count)  # Retain objects against recycled ids.
        return count

    def membership(self, t):
        """Sum of contains() ticks over every valid value, without enumeration."""
        self.budget.tick()
        if id(t) in self.membership_cache:
            return self.membership_cache[id(t)][1]
        n = self.size(t)
        terms = [n]  # contains checks the outer node for every value.
        if t.kind == "record":
            children = [v for _, v in t.parts]
            for i, child in enumerate(children):
                terms.append(
                    _combine(
                        [self.membership(child), *(self.size(v) for j, v in enumerate(children) if i != j)],
                        multiply=True,
                    )
                )
        elif t.kind == "sum":
            terms.extend(self.membership(v) for _, v in t.parts)
        elif t.kind == "vector" and t.parts[1]:
            child, length = t.parts
            terms.append(
                _combine(
                    [(length, True), self.membership(child), *([self.size(child)] * (length - 1))],
                    multiply=True,
                )
            )
        value = _combine(terms, multiply=False)
        self.membership_cache[id(t)] = (t, value)
        return value


def check(plan, view, budget, *, profile=PROFILE, reject=True):
    counter = Counter(budget)
    entries = []
    for child_index, child in enumerate(plan["children"]):
        for index, header in enumerate(child["interfaces"].values()):
            budget.tick()
            kind = header["kind"]
            if kind == "type":
                continue
            specs = (
                header["params"].values()
                if kind in {"function", "assertion"}
                else [header["state"], header["parameters"]]
                if kind == "transition"
                else [header["state"]]
            )
            types = [view.parse(t) for t in specs]
            sizes = [counter.size(t) for t in types]
            n, exact = _combine(sizes, multiply=True)
            work, work_exact = n, exact
            if profile == PROFILE:
                # At least one enumeration/yield tick plus one call/evaluate tick.
                # Body/result/helper work is deliberately excluded. Every function
                # call validates all arguments, independently of type parsing reuse.
                terms = [_combine([(2, True), (n, exact)], multiply=True)]
                if kind == "function":
                    for i, t in enumerate(types):
                        terms.append(
                            _combine(
                                [counter.membership(t), *(s for j, s in enumerate(sizes) if i != j)],
                                multiply=True,
                            )
                        )
                work, work_exact = _combine(terms, multiply=False)
            entries.append(
                {
                    "path": ["plan", "children", child_index, "interfaces", index],
                    "kind": kind,
                    "input_assignments_lower_bound": n,
                    "count_exact": exact,
                    **(
                        {"validation_work_lower_bound": work, "work_bound_exact": work_exact}
                        if profile == PROFILE
                        else {}
                    ),
                }
            )
    total, exact = _combine(
        ((v["input_assignments_lower_bound"], v["count_exact"]) for v in entries), multiply=False
    )
    remaining = max(0, budget.max_work - budget.used)
    work, work_exact = _combine(
        (
            (
                v.get("validation_work_lower_bound", v["input_assignments_lower_bound"]),
                v.get("work_bound_exact", v["count_exact"]),
            )
            for v in entries
        ),
        multiply=False,
    )
    result = {
        "profile": profile,
        "authority": "local_structural_check",
        "measure": "finite_input_assignment_lower_bound"
        if profile == LEGACY_PROFILE
        else "finite_validation_work_lower_bound",
        "input_assignments_lower_bound": total,
        "count_exact": exact,
        **(
            {"validation_work_lower_bound": work, "work_bound_exact": work_exact}
            if profile == PROFILE
            else {}
        ),
        "available_validation_work": remaining,
        "interface_count": len(entries),
        "largest_interfaces": sorted(
            entries, key=lambda v: -v.get("validation_work_lower_bound", v["input_assignments_lower_bound"])
        )[:8],
        "interfaces_complete": len(entries) <= 8,
        "semantic_scope_verified": False,
        "full_validation_required": True,
        "status": "lower_bound_exceeds_budget" if work > remaining else "lower_bound_within_budget",
    }
    if work > remaining and reject:
        error = PreparationError("representation", "representation_capacity_exceeded")
        error.diagnostic.update(
            authority="local_structural_check",
            scope="representation_capacity",
            checked_capacity=result,
            provider_report=None,
            checked_error=None,
            semantic_scope_verified=False,
            next_action="prepare_smaller_connected_representation",
            automatic_replanning=False,
            learning_started=False,
        )
        raise error
    return result
