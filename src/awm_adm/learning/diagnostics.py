"""Service-authored capacity diagnostics, without prompts or provider exception text."""

from ..runtime.protocol import RuntimeFault


def admission_capacity(report):
    """Expose the first local exhaustion site, never provider/source prose."""
    for _ in range(4):
        error = report.get("error") or {}
        if error.get("code") == "resource_exhausted":
            context = error.get("context") or {}
            values = {
                k: context[k]
                for k in ("work", "work_limit", "elapsed_ms", "time_limit_ms")
                if type(context.get(k)) is int and context[k] >= 0
            }
            exhausted = context.get("exhausted")
            if isinstance(exhausted, list) and exhausted and all(v in {"work", "time"} for v in exhausted):
                values["exhausted"] = exhausted
            phase = report.get("phase")
            if phase not in {
                "structure",
                "types",
                "syntax",
                "refinements",
                "exhaustive_validation",
                "artifacts",
            }:
                phase = "admission"
            symbol = report.get("symbol")
            import re

            if (
                not isinstance(symbol, str)
                or len(symbol) > 512
                or not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9.]*", symbol)
            ):
                symbol = None
            completed = report.get("symbol_inputs_completed")
            is_budget = (
                bool(values.get("exhausted")) or error.get("message") == "Computation budget exhausted"
            )
            return {
                "code": "resource_exhausted",
                "stage": "admission",
                "phase": phase,
                "authority": "local_checker",
                "scope": "computation_capacity" if is_budget else "local_capacity",
                "message": (
                    "Local admission checking exhausted its computation budget. "
                    if is_budget
                    else "Local admission checking reached a resource limit. "
                )
                + "This objective was not published; earlier accepted knowledge is preserved.",
                "symbol": symbol,
                "symbol_inputs_completed": completed if type(completed) is int and completed >= 0 else None,
                "budget": values,
                "checked_error": {"code": "resource_exhausted", "context": values},
                "provider_report": None,
                "automatic_retry": False,
                "next_action": "review_representation_and_checking_cost",
            }
        nested = report.get("admission")
        if not isinstance(nested, dict):
            return None
        report = nested
    return None


class LimitExceeded(RuntimeFault):
    def __init__(self, scope, name, required, available):
        message = (
            f"The {scope} {name} limit cannot accommodate this call "
            f"(required {required:,}; available {available:,}). This call was not sent."
        )
        super().__init__("invalid_limits", message)
        self.diagnostic = {
            "stage": "provider_reservation",
            "code": "aggregate_exhausted" if scope == "aggregate" else "call_limit_exceeded",
            "scope": scope,
            "limit": name,
            "required": required,
            "available": max(0, available),
            "message": message,
            "provider_call_dispatched": False,
        }


class InputCapacityExceeded(RuntimeFault):
    def __init__(self, required, available):
        message = (
            f"The prepared provider request needs an input reservation of {required:,}, "
            f"above the configured limit of {available:,}. This call was not sent. "
            "These figures are conservative size estimates, not measured token usage."
        )
        super().__init__("invalid_limits", message)
        self.diagnostic = {
            "stage": "provider_reservation",
            "scope": "call",
            "code": "input_capacity_exceeded",
            "message": message,
            "required_input_reservation": required,
            "available_input_reservation": available,
            "measurement": "conservative_input_estimate",
            "provider_call_dispatched": False,
        }


def learning_progress(episode):
    from ..engine.acquisition import validate_contract

    # The public direct API also permits the engine's default exploratory contract.
    contract = validate_contract(episode["body"]["task"]["acquisition_contract"])
    required = set(contract["required_symbols"])
    defined = set((episode.get("draft") or {}).get("declarations", {}))
    return {
        "required_definitions": len(required),
        "constructed_definitions": len(required & defined),
        "missing_definitions": len(required - defined),
    }


class EpisodeCapacityExceeded(RuntimeFault):
    def __init__(self, episode, usage, resource, required):
        limit = episode["body"]["limits"]["max_" + resource]
        progress = learning_progress(episode)
        code = "learning_call_limit_reached" if resource == "calls" else "learning_token_limit_reached"
        message = (
            f"Learning stopped after {usage['calls']} of {episode['body']['limits']['max_calls']} calls; "
        )
        message += (
            f"{progress['missing_definitions']} of {progress['required_definitions']} required definitions "
            "remain unfinished. "
            if progress["missing_definitions"]
            else "no complete candidate passed admission. "
        )
        if resource != "calls":
            message += f"The {resource.replace('_', ' ')} budget cannot fit another call. "
        message += "No additional provider call was sent; the private draft was not published."
        super().__init__(code, message)
        self.diagnostic = {
            "stage": "learning",
            "code": code,
            "scope": "episode",
            "resource": resource,
            "used": usage[resource],
            "limit": limit,
            "required": required,
            "available": max(0, limit - usage[resource]),
            "calls_used": usage["calls"],
            "calls_limit": episode["body"]["limits"]["max_calls"],
            **progress,
            "message": message,
            "provider_call_dispatched": False,
        }


def check_episode_capacity(episode, usage, reservation):
    for resource, amount in reservation.items():
        if usage[resource] + amount > episode["body"]["limits"]["max_" + resource]:
            raise EpisodeCapacityExceeded(episode, usage, resource, amount)


def capacity_diagnostic(error):
    # Only this locally constructed exception can supply these public fields.
    from ..capacity.policy import CapacityViolation
    from ..temporal_evidence.capacity import CatalogCapacity
    from .feedback import RepairContextUnavailable

    if (
        isinstance(error, RuntimeFault)
        and error.code == "resource_exhausted"
        and getattr(error, "local_diagnostic", None)
    ):
        diagnostic = admission_capacity({"error": {"code": error.code, "context": error.local_diagnostic}})
        diagnostic.update(stage="local_computation", phase="local_computation")
        diagnostic["capacity_reason"] = error.local_diagnostic["reason"]
        return diagnostic

    return (
        error.diagnostic
        if isinstance(
            error,
            (
                InputCapacityExceeded,
                LimitExceeded,
                EpisodeCapacityExceeded,
                RepairContextUnavailable,
                CatalogCapacity,
                CapacityViolation,
            ),
        )
        else None
    )
