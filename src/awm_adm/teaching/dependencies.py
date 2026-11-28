"""Close a conversational correction over its accepted dependency graph."""

from ..engine.admission import dependent_closure
from ..engine.errors import InvalidIR


def preserve_dependents(model, plan, budget):
    """Keep unrequested dependent bodies pinned; all are admitted again atomically.

    Explicitly revised declarations remain provider work. Reusing an accepted body
    is not importing proof status or asserting that it still passes validation.
    Overlapping correction groups must be expressed as one atomic child.
    """
    accepted = model.index
    owners = {s: i for i, c in enumerate(plan["children"]) for s in c["interfaces"]}
    retained = []
    for i, child in enumerate(plan["children"]):
        roots = set(child["interfaces"]) & accepted.keys()
        if roots and child["kind"] != "correction":
            raise InvalidIR("Existing symbols need an explicit correction objective")
        affected = dependent_closure(model, roots, budget) if roots else set()
        extra = sorted(affected - child["interfaces"].keys())
        if any(s in owners and owners[s] != i for s in extra):
            raise InvalidIR("Dependent corrections must be in the same atomic teaching child")
        pinned = {}
        for symbol in extra:
            declaration = model.declaration(symbol)
            if declaration["kind"] == "presentation":
                raise InvalidIR("Dependent presentation reconstruction requires explicit local design")
            pinned[symbol] = accepted[symbol]
            owners[symbol] = i
        retained.append(pinned)
    return retained
