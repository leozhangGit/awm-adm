"""Non-executable provider reports; never model evidence or admission authority."""

from ..engine.errors import InvalidIR

FIELDS = ("affected_symbol", "input_id", "source_condition", "missing_distinction", "suggested_change")


def schema():
    return {
        "anyOf": [
            {
                "type": "object",
                "properties": {name: {"type": ["string", "null"]} for name in FIELDS},
                "required": list(FIELDS),
                "additionalProperties": False,
            },
            {"type": "null"},
        ]
    }


def validate(issue):
    if issue is None:
        return
    if not isinstance(issue, dict) or set(issue) != set(FIELDS):
        raise InvalidIR("Representation issue must contain only its diagnostic fields")
    if any(value is not None and not isinstance(value, str) for value in issue.values()):
        raise InvalidIR("Representation issue fields must be strings or null")


def report(issue, task):
    """Bound displayed prose and check literal references, not semantic claims."""
    contract = task.get("acquisition_contract") or {}
    symbol, input_id, quote = (issue[k] for k in FIELDS[:3])
    inputs = task.get("owner_inputs")
    inputs = inputs if isinstance(inputs, list) else []
    matches = [i for i in inputs if isinstance(i, dict) and i.get("id") == input_id] if input_id else []
    linked = matches[0] if len(matches) == 1 else {}
    text = linked.get("text")
    return {
        **{name: value[:1024] if value is not None else None for name, value in issue.items()},
        "truncated_fields": [name for name, value in issue.items() if value and len(value) > 1024],
        "reference_checks": {
            "affected_symbol_in_contract": symbol in contract.get("interfaces", {}) if symbol else None,
            "input_id_in_task": bool(matches) if input_id else None,
            "source_quote_in_input": quote in text if isinstance(text, str) and quote else None,
            "authority": "local_reference_check_only",
        },
    }
