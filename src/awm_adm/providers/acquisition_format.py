"""Service-only stop classification; executable decoding and validation stay in the core."""

from copy import deepcopy

from ..engine import construction_format, provider_format
from ..engine.acquisition import check_size
from ..engine.data import encode, read_json, thaw
from ..engine.errors import InvalidIR
from . import representation_issue

SERVICE_STOPS = ("needs_repair_context", "needs_replanning")


def response_schema(contract, *, construction):
    schema = (construction_format if construction else provider_format).response_schema(contract)
    if not construction:
        schema["properties"]["status"]["enum"].extend(SERVICE_STOPS)
        schema["properties"]["representation_issue"] = representation_issue.schema()
        schema["required"].append("representation_issue")
        return schema
    alternatives = schema["properties"]["result"]["anyOf"]
    stopped = next(x for x in alternatives if x["properties"]["status"]["enum"] == ["needs_evidence"])
    for status in SERVICE_STOPS:
        internal = deepcopy(stopped)
        internal["properties"]["status"]["enum"] = [status]
        if status == "needs_replanning":
            internal["properties"]["representation_issue"] = representation_issue.schema()
            internal["required"].append("representation_issue")
        alternatives.append(internal)
    return schema


def decode(source, budget, contract, *, construction):
    check_size(source, contract)
    parsed = thaw(read_json(source))
    result = parsed.get("result") if construction and isinstance(parsed, dict) else parsed
    internal = result.get("status") if isinstance(result, dict) else None
    internal = internal if internal in SERVICE_STOPS else None
    issue = None
    if isinstance(result, dict) and "representation_issue" in result:
        issue = result["representation_issue"]
        representation_issue.validate(issue)
        if issue is not None and internal != "needs_replanning":
            raise InvalidIR("Only a representation stop may carry a representation issue")
        if construction and internal != "needs_replanning":
            raise InvalidIR("Unexpected representation issue outside a construction stop")
        result.pop("representation_issue")
        source = encode(parsed)
    if internal:
        # Normalize only the service's non-executable stop discriminator. The
        # unchanged closed core decoder still rejects extra fields or definitions.
        result["status"] = "needs_evidence"
        source = encode(parsed)
    decoded = (
        construction_format.decode_update(source, budget, contract)
        if construction
        else provider_format.decode_proposal(source, budget, contract)
    )
    if internal:
        if decoded.get("declarations") or decoded.get("retractions"):
            raise InvalidIR("A service stop cannot contain executable changes")
        decoded["status"] = internal
        if issue is not None:
            decoded["representation_issue"] = issue
    return decoded
