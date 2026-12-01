"""Versioned task-example envelopes; executable typing remains locally checked."""

from typing import Literal

from pydantic import Field, JsonValue

from ..contracts import ClosedModel, Digest, Symbol


class TaskCase(ClosedModel):
    symbol: Symbol
    inputs: dict[str, JsonValue]
    expected: JsonValue
    conditions: list[list[int]] = Field(max_length=2048)


class TaskCases(ClosedModel):
    profile: Literal["adm-task-cases/1"]
    authority: Literal["provider_proposed_examples"]
    coverage_digest: Digest
    cases: list[TaskCase] = Field(max_length=2048)
    digest: Digest


class CaseResult(ClosedModel):
    index: int = Field(ge=0, lt=2048)
    actual: JsonValue
    passed: bool


class TaskCaseCheck(ClosedModel):
    profile: Literal["adm-task-case-check/1"]
    authority: Literal["local_interpreter_examples"]
    suite_digest: Digest
    theory_root: Digest
    dependencies: dict[Symbol, Digest]
    prior_context: dict
    status: Literal["passed", "not_applicable", "mismatch", "inconclusive"]
    complete: bool
    executed: int = Field(ge=0, le=2048)
    total: int = Field(ge=0, le=2048)
    results: list[CaseResult] = Field(max_length=2048)
    work: int = Field(ge=0)
    error: dict | None
    semantic_scope_verified: Literal[False]
    external_truth: Literal["not_established"]
