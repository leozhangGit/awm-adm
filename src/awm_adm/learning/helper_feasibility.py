"""Structural private-helper cost feedback; never a replacement for admission."""

from ..engine import types as ty
from ..engine.errors import ADMError
from ..teaching.construction_policy import PROFILE as CONSTRUCTION_PROFILE
from ..teaching.diagnostics import PreparationError
from ..teaching.feasibility import Counter
from ..teaching.feasibility import check as check_interfaces

PROFILE = "adm-private-helper-feasibility/1"


class HelperCapacityExceeded(ADMError):
    code = "helper_capacity_exceeded"


class UncountedType(Exception):
    pass


class TypeView:
    def __init__(self, base, declarations, budget):
        self.base, self.declarations, self.budget = base, declarations, budget
        self.resolved, self.visiting = {}, set()

    def resolve(self, symbol):
        self.budget.tick()
        if symbol in self.resolved:
            return self.resolved[symbol]
        if symbol in self.visiting:
            raise UncountedType()
        header = self.declarations.get(symbol)
        if header is None and symbol in self.base.index:
            header = self.base.declaration(symbol)
        if header is None or header.get("kind") != "type":
            # Incomplete dependencies and synthesized/refined carriers still go
            # to the ordinary construction/admission checks, not a guessed count.
            raise UncountedType()
        self.visiting.add(symbol)
        try:
            value = self.parse(header["type"])
            self.resolved[symbol] = value
            return value
        finally:
            self.visiting.remove(symbol)

    def parse(self, spec):
        self.budget.tick()
        return ty.parse(spec, self.resolve)


def check(body, base, contract, declarations, budget):
    if body["task"].get("construction_profile") != CONSTRUCTION_PROFILE:
        return None  # Explicit direct/historical contracts retain their scope.
    helpers = set(declarations) - set(contract["required_symbols"])
    if not helpers:
        return None
    headers = {**contract["interfaces"], **declarations}
    view = TypeView(base, headers, budget)
    counter = Counter(budget)
    counted, uncounted = {}, []
    for symbol, header in headers.items():
        budget.tick()
        if header["kind"] not in {"function", "assertion", "goal", "transition"}:
            continue
        specs = (
            header["params"].values()
            if header["kind"] in {"function", "assertion"}
            else [header["state"], header["parameters"]]
            if header["kind"] == "transition"
            else [header["state"]]
        )
        try:
            for spec in specs:
                counter.size(view.parse(spec))
        except (UncountedType, PreparationError):
            uncounted.append(symbol)
            continue
        counted[symbol] = header
    exceeded = False
    try:
        result = check_interfaces({"children": [{"interfaces": counted}]}, view, budget)
    except PreparationError as error:
        if error.diagnostic["code"] != "representation_capacity_exceeded":
            raise
        result = error.diagnostic["checked_capacity"]
        exceeded = True
    symbols = list(counted)
    for entry in result["largest_interfaces"]:
        symbol = symbols[entry.pop("path")[-1]]
        entry.update(symbol=symbol, role="helper" if symbol in helpers else "required")
    result.update(
        profile=PROFILE,
        scope="proposed_private_interfaces",
        helper_count=len(helpers),
        uncounted_symbols=uncounted[:8],
        uncounted_symbols_complete=len(uncounted) <= 8,
        coverage_complete=not uncounted,
    )
    if exceeded:
        raise HelperCapacityExceeded(
            "The proposed private interfaces exceed remaining validation work even before body checks. "
            "Replace excessive helpers with a smaller faithful representation within the fixed contract. "
            "This update was not retained; earlier private definitions and accepted knowledge are unchanged.",
            checked_capacity=result,
            next_action="revise_private_helpers",
            draft_update_retained=False,
            full_validation_required=True,
        )
    return result
