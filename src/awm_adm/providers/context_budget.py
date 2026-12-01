"""Fit optional disclosure to the captured whole-call budget, before dispatch."""

from ..learning.diagnostics import InputCapacityExceeded
from ..llm_limits import captured_call


def prepare(owner, build):
    # Rebuilding a smaller selected catalog is local work, never a provider retry.
    # Mandatory inputs, evidence, requirements and required closures are not cut.
    available = captured_call(owner)["max_input_tokens"]
    size = min(262144, max(1024, available // 4))
    while True:
        try:
            return build(size)
        except InputCapacityExceeded:
            if size == 1024:
                raise
            size = max(1024, size // 2)
