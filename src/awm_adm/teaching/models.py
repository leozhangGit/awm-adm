"""Closed local preparation proposals and the historical provider envelope."""

from typing import Literal, Self

from pydantic import Field, model_validator

from ..contracts import ClosedModel, Identifier
from ..language.models import VocabularyBatch
from ..sources.models import Projection, SourcePermission
from ..temporal_evidence.models import CatalogBatch
from ..work_limits import TEACH_MESSAGES


class Material(ClosedModel):
    projection: Projection
    sources: list[SourcePermission] = Field(min_length=1, max_length=16)

    @model_validator(mode="after")
    def permissions(self) -> Self:
        if len({s.source_id for s in self.sources}) != len(self.sources):
            raise ValueError("Source identities must be unique")
        # Provider output cannot grant disclosure authority; the service derives it from submitted scope.
        if any(s.allow_external for s in self.sources):
            raise ValueError("Source proposals cannot grant external disclosure")
        if (
            len(self.projection.entities) * len(self.projection.predicates) * len(self.projection.cells)
            > 4096
        ):
            raise ValueError("Narrow source coverage to at most 4096 finite cells")
        return self


class Child(ClosedModel):
    kind: Literal["capability", "facts", "correction"]
    objective: str = Field(min_length=1, max_length=2000)
    input_ids: list[Identifier] = Field(min_length=1, max_length=TEACH_MESSAGES)
    interfaces: dict = Field(default_factory=dict, max_length=32)
    material: Material | None = None

    @model_validator(mode="after")
    def shape(self) -> Self:
        if not self.interfaces and self.material is None:
            raise ValueError("Each child needs an interface or finite source mapping")
        if self.kind == "capability" and not self.interfaces:
            raise ValueError("A capability needs receiver interfaces")
        if self.kind == "facts" and (self.material is None or self.interfaces):
            raise ValueError("Observations require a source mapping, not executable rules")
        return self


class Plan(ClosedModel):
    profile: Literal["awm-adm-teaching-plan/1"] = "awm-adm-teaching-plan/1"
    kind: Literal["capability", "facts", "correction", "mixed"]
    summary: str = Field(min_length=1, max_length=2000)
    children: list[Child] = Field(min_length=1, max_length=4)
    vocabulary: VocabularyBatch = Field(default_factory=VocabularyBatch)
    requirements: dict | None = None

    @model_validator(mode="after")
    def kinds(self) -> Self:
        kinds = {c.kind for c in self.children}
        if (self.kind == "mixed" and len(kinds) < 2) or (self.kind != "mixed" and kinds != {self.kind}):
            raise ValueError("Parent intent must match its typed children")
        return self


class TemporalMaterial(Material):
    projection: CatalogBatch


class TemporalChild(Child):
    material: TemporalMaterial | None = None


class TemporalPlan(Plan):
    profile: Literal["awm-adm-teaching-plan/2"] = "awm-adm-teaching-plan/2"
    children: list[TemporalChild] = Field(min_length=1, max_length=4)


class Reply(ClosedModel):
    """Legacy prompt /1 and /2 only; native replies live in provider_format."""

    status: Literal["ready", "needs_clarification", "unsupported"]
    message: str = Field(min_length=1, max_length=2000)
    plan_json: str | None = Field(max_length=65536)

    @model_validator(mode="after")
    def shape(self) -> Self:
        if (self.status == "ready") != (self.plan_json is not None):
            raise ValueError("Only a ready proposal contains a plan")
        return self


REPLY_SCHEMA = {
    "type": "object",
    "properties": {
        "status": {"type": "string", "enum": ["ready", "needs_clarification", "unsupported"]},
        "message": {"type": "string"},
        "plan_json": {"type": ["string", "null"]},
    },
    "required": ["status", "message", "plan_json"],
    "additionalProperties": False,
}


class ReaffirmingChild(Child):
    kind: Literal["capability", "facts", "correction", "reaffirmation"]
    reuse_symbols: list[str] = Field(default_factory=list, max_length=32)

    @model_validator(mode="after")
    def shape(self) -> Self:
        if self.kind == "reaffirmation":
            if not self.reuse_symbols or self.interfaces or self.material is not None:
                raise ValueError("Reaffirmation needs existing symbols and no interfaces or source mapping")
            if len(set(self.reuse_symbols)) != len(self.reuse_symbols):
                raise ValueError("Reaffirmation symbols must be unique")
            return self
        if self.reuse_symbols:
            raise ValueError("Only reaffirmation can select reuse symbols")
        return super().shape()


class ReaffirmingTemporalChild(ReaffirmingChild):
    material: TemporalMaterial | None = None


class ReaffirmingPlan(Plan):
    profile: Literal["awm-adm-teaching-plan/3"] = "awm-adm-teaching-plan/3"
    kind: Literal["capability", "facts", "correction", "reaffirmation", "mixed"]
    children: list[ReaffirmingChild] = Field(min_length=1, max_length=4)


class ReaffirmingTemporalPlan(ReaffirmingPlan):
    profile: Literal["awm-adm-teaching-plan/4"] = "awm-adm-teaching-plan/4"
    children: list[ReaffirmingTemporalChild] = Field(min_length=1, max_length=4)
