"""Service working limits; finite syntax and admission rules remain independent."""

from pydantic import Field

from .capacity.policy import CapacityViolation
from .contracts import ClosedModel

ASK_MESSAGES = 4
TEACH_BYTES = 131_072
TEACH_MESSAGES = 8
MATERIAL_REFERENCES = TEACH_MESSAGES * 9


class WorkPolicy(ClosedModel):
    model_count: int = Field(default=10, ge=1, le=100, strict=True)
    teach_input_bytes: int = Field(default=TEACH_BYTES, ge=1024, le=TEACH_BYTES, strict=True)
    teach_messages: int = Field(default=TEACH_MESSAGES, ge=1, le=TEACH_MESSAGES, strict=True)
    teach_objectives: int = Field(default=4, ge=1, le=4, strict=True)
    teach_interfaces: int = Field(default=32, ge=1, le=32, strict=True)
    acquisition_bytes: int = Field(default=131_072, ge=1024, le=131_072, strict=True)
    private_draft_bytes: int = Field(default=262_144, ge=1024, le=262_144, strict=True)
    history_turns: int = Field(default=6, ge=1, le=6, strict=True)
    history_bytes: int = Field(default=16_384, ge=1024, le=16_384, strict=True)
    attachment_bytes: int = Field(default=262_144, ge=1, le=262_144, strict=True)
    source_item_bytes: int = Field(default=262_144, ge=1, le=2_097_152, strict=True)
    source_batch_bytes: int = Field(default=2_097_152, ge=1, le=2_097_152, strict=True)
    source_batch_items: int = Field(default=100, ge=1, le=1000, strict=True)
    source_claims: int = Field(default=100, ge=1, le=100, strict=True)

    @classmethod
    def bounds(cls):
        return {
            key: {
                "minimum": value["minimum"],
                "maximum": value["maximum"],
                "unit": "bytes" if key.endswith("bytes") else "items",
            }
            for key, value in cls.model_json_schema()["properties"].items()
        }


def captured(owner):
    if owner and owner.get("work_policy"):
        return WorkPolicy.model_validate(owner["work_policy"])
    # Old queued work retains its original service working contract.
    return WorkPolicy(teach_input_bytes=24576, teach_messages=4, acquisition_bytes=65536)


def check(resource, required, limit, *, scope="teaching_input"):
    if required > limit:
        raise CapacityViolation(
            resource,
            scope,
            required,
            limit,
            current=0,
            layer="service_work_policy",
            provider_call_dispatched=True if scope == "preparation" else False,
        )
