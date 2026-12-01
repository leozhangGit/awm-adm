"""Scope fence for components introduced by a receiver-owned representation repair."""

from ..engine.errors import InvalidIR
from ..engine.model import declaration_references


def check(scope, declarations, budget):
    if scope is None:
        return
    pending, reached = list(scope["roots"]), set()
    while pending:
        budget.tick()
        symbol = pending.pop()
        if symbol in reached:
            continue
        reached.add(symbol)
        if symbol in declarations:
            pending.extend(declaration_references(declarations[symbol]) - reached)
    if not set(scope["added"]) <= reached:
        raise InvalidIR(
            "A repaired component must support an original entry operation through declaration dependencies; "
            "unrelated added capabilities cannot publish.",
            diagnostic="unconnected_repair_component",
        )
