"""Closed descriptive profiles; syntax validity does not certify their meaning."""

from typing import Literal

from pydantic import Field

from ..contracts import ClosedModel, Digest, Symbol


class InputMeaning(ClosedModel):
    path: str = Field(max_length=256)
    type: dict
    origin: Literal["caller_supplied_when_invoked"]
    meaning: list[str] = Field(max_length=8)


class OutputMeaning(ClosedModel):
    path: Literal[""]
    meaning: str = Field(max_length=1024)
    role: Literal["conditional_obligation", "provider_described_value"]


class CapabilityDescription(ClosedModel):
    profile: Literal["adm-capability-description/1"]
    symbol: Symbol
    definition_digest: Digest
    dependencies: dict[Symbol, Digest]
    purpose: str = Field(max_length=2000)
    fields_abbreviated: list[str] = Field(max_length=1024)
    inputs: list[InputMeaning]
    outputs: list[OutputMeaning] = Field(max_length=32)
    scope: str = Field(max_length=1024)
    knowledge_intent_roles: list[Literal["adopted_rule", "adopted_premise", "observation", "unspecified"]]
    shared_task_artifact: Digest
    condition_indexes: list[int] = Field(max_length=256)
    interpretation_authority: Literal["provider_proposed"]
    semantic_scope_verified: Literal[False]
    external_truth: Literal["not_established"]
    human_review: Literal["not_established"]


class DiscoveryBinding(ClosedModel):
    profile: Literal["adm-capability-discovery/1"]
    status: Literal["ready"]
    theory_root: Digest
    support_root: Digest


class CapabilityDiscovery(ClosedModel):
    binding: DiscoveryBinding
    scanned: int = Field(ge=0)
    matched: int = Field(ge=0)
    selected: int = Field(ge=0, le=256)
    described: int = Field(ge=0, le=256)
    descriptions_omitted: int = Field(default=0, ge=0, le=256)
    omitted: int = Field(ge=0)
    dependencies_complete: bool
    missing_dependency_count: int = Field(ge=0)
    omission_reason: Literal["count_or_byte_bound"] | None
    meaning: str
