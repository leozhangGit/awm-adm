"""Receiver-owned helper scope for new conversational construction tasks."""

from ..engine.artifacts import digest
from ..engine.data import encode
from ..engine.errors import InvalidIR

PROFILE = "awm-adm-teach-construction/1"

GUIDANCE = """
A requested operation describes behavior, not the number of implementation functions.
Prefer connected finite components for repeated or branching logic rather than a
large duplicated inline expression. Put cooperating interfaces in the SAME child
when they must be constructed and published atomically. Preserve shared invocation
inputs, ordering, short-circuit/error precedence and the requested final result.
Do not replace a connected decision with unrelated projections or independent
claims. Decomposition must not invent observations, change observation into adoption,
omit exceptional branches or introduce assumptions absent from the supplied meaning.
Declare known component interfaces up front using ordinary function/type headers.
Additional pure-function helpers may be supplied later only at receiver-permitted
names within that child's unchanged declaration/byte limits. They support the
requested definitions; they are not extra objectives or independent evidence.
Do not invent a helper permission field in a header or require one giant function
merely because the user requested one operation. Do not claim constructibility or
external truth from a syntactically valid interface. Never change an existing
acquisition contract in place to repair a representation.
"""


def helper_names(task, child, index, occupied, limit):
    if task.get("construction_profile") != PROFILE or not child["interfaces"]:
        return []
    count = max(0, limit - len(child["interfaces"]))
    namespace = (
        "adm_aux_"
        + digest(
            encode(
                {
                    "context": task["context"],
                    "inputs": task["input_ids"],
                    "child": index,
                    "interfaces": child["interfaces"],
                }
            )
        ).split(":")[-1][:24]
    )
    names = [f"{namespace}.part_{i + 1}" for i in range(count)]
    if set(names) & occupied:
        raise InvalidIR("Receiver helper names overlap existing or proposed declarations")
    return names


def check_helpers(body, base, contract, declarations):
    if body["task"].get("construction_profile") != PROFILE:
        return  # Historical/direct contracts retain their explicit core scope.
    for symbol in set(declarations) - set(contract["required_symbols"]):
        if symbol in base.index or declarations[symbol].get("kind") != "function":
            raise InvalidIR("A conversational helper must be a fresh pure function", symbol=symbol)
