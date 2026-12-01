"""Check untrusted preparation in the bounded network-free compute process.

Headers are checked without fabricating executable bodies or a serving Model.
Requirements remain proposals, never evidence of independent domain correctness.
"""

from pydantic import ValidationError

from ..capacity.policy import CapacityViolation
from ..engine import types as ty
from ..engine import validate_snapshot
from ..engine.acquisition import validate_contract
from ..engine.artifacts import digest
from ..engine.conformance import validate_policy
from ..engine.construction import interfaces
from ..engine.data import encode, name, thaw
from ..engine.errors import ADMError, ResourceLimit, TypeMismatch
from ..engine.model import declaration_references
from ..language.parser import catalog, validate_vocabulary
from ..language.vocabulary import effective_vocabulary
from ..runtime.protocol import unpack
from ..wire import check_tree, decode
from .construction_policy import helper_names
from .coverage import check as check_coverage
from .dependencies import preserve_dependents
from .diagnostics import PreparationError, diagnostic
from .feasibility import PROFILES as REPRESENTATION_PROFILES
from .feasibility import check as check_feasibility
from .materials import bind_plan
from .models import Plan, ReaffirmingPlan, ReaffirmingTemporalPlan, Reply, TemporalPlan
from .provider_format import (
    COVERED_LEGACY_PROFILE,
    COVERED_TEMPORAL_PROFILE,
    MATERIAL_PROFILE,
    MEASURED_LEGACY_PROFILE,
    MEASURED_TEMPORAL_PROFILE,
    PROFILE,
    REUSE_LEGACY_PROFILE,
    REUSE_TEMPORAL_PROFILE,
    SHARED_PROFILE,
    TEMPORAL_PROFILE,
    AssessedLegacyReply,
    AssessedTemporalReply,
    CoveredLegacyReply,
    CoveredTemporalReply,
    MeasuredLegacyReply,
    MeasuredTemporalReply,
    ReaffirmingLegacyReply,
    ReaffirmingTemporalReply,
    SelectedReply,
    SharedReply,
    TemporalReply,
    WireReply,
    expand_shared_projection,
    local_plan,
)
from .readiness import LEGACY_PROFILE as ASSESSED_LEGACY_PROFILE
from .readiness import TEMPORAL_PROFILE as ASSESSED_TEMPORAL_PROFILE
from .readiness import normalize as normalize_assessment


class Headers:
    """Vocabulary validation view; explicitly not an executable model."""

    def __init__(self, accepted, proposed, budget):
        self.declarations = {**accepted.document()["declarations"], **proposed}
        self.types = {}
        self.proposed, self.budget, self.visiting = proposed, budget, set()
        for symbol, header in proposed.items():
            if header["kind"] == "type":
                self.resolve(symbol)
        for header in proposed.values():
            for field in ("params",):
                if field in header:
                    if not isinstance(header[field], dict) or len(header[field]) > 32:
                        raise ValueError("Use at most 32 named parameters")
                    for param, spec in header[field].items():
                        name(param)
                        self.parse(spec)
            for field in ("returns", "state", "parameters"):
                if field in header:
                    self.parse(header[field])

    def resolve(self, symbol):
        self.budget.tick()
        if symbol not in self.types and symbol in self.declarations:
            if symbol in self.visiting:
                raise ValueError("Cyclic proposed type")
            header = self.declarations[symbol]
            if header["kind"] != "type":
                raise ValueError("Type reference must name a type")
            self.visiting.add(symbol)
            t = self.parse(header["type"])
            self.visiting.remove(symbol)
            self.types[symbol] = t
            return t
        if symbol not in self.types:
            raise ValueError("Unknown type reference")
        t = self.types[symbol]
        self.size(t)
        return t

    def parse(self, spec):
        t = ty.parse(spec, self.resolve)
        self.size(t)
        return t

    def size(self, t):
        self.budget.tick()
        if t.kind == "bool":
            n = 2
        elif t.kind == "int":
            n = t.parts[1] - t.parts[0] + 1
        elif t.kind == "enum":
            n = len(t.parts)
        elif t.kind == "vector":
            n = self.size(t.parts[0]) ** t.parts[1]
        elif t.kind in {"record", "sum"}:
            n = 1 if t.kind == "record" else 0
            for _, part in t.parts:
                count = self.size(part)
                n = n * count if t.kind == "record" else n + count
                if n > 65536:
                    break
        else:
            raise ValueError(
                "Preparation supports plain finite carriers; refinement and presentation synthesis need explicit local design"
            )
        if not 1 <= n <= 65536:
            raise ValueError("Narrow each proposed carrier to between 1 and 65536 values")
        return n

    def document(self):
        return {"declarations": self.declarations}

    def capabilities(self, *, budget):
        budget.tick()
        return {"modules": sorted({s.rsplit(".", 1)[0] for s in self.declarations})}

    def validate_value(self, spec, value, *, budget):
        if not ty.contains(self.parse(spec), value, budget, None):
            raise TypeMismatch("Value alias is outside its parameter carrier")


def compute(task, budget):
    checked = validate_snapshot(unpack(task["snapshot"]), budget=budget)
    model = checked["model"]
    if (
        model.version != task["context"]["theory_version"]
        or digest(encode(checked["support"])) != task["context"]["support_root"]
    ):
        raise ValueError("Teaching context does not match accepted snapshot")
    vocabulary, _ = effective_vocabulary(model, task["vocabulary"], budget)
    from .capabilities import index as capability_index

    base = {
        "catalog": catalog(
            model,
            vocabulary,
            budget,
            utterance=task.get("catalog_utterance", ""),
            max_bytes=task.get("context_bytes", 262144),
            capabilities=capability_index(checked, budget),
        ),
        "requirements": thaw(checked["conformance"]),
    }
    if task["operation"] == "teaching_catalog":
        if "capacity_interfaces" in task:
            from .preparation_review import measure

            base["checked_capacity"] = measure(task["capacity_interfaces"], model, budget)
        return {**base, "work": budget.used}
    stage = {"name": "wire"}
    try:
        return check_reply(task, budget, model, vocabulary, base, stage)
    except CapacityViolation as error:
        return {"failure": error.diagnostic, "work": budget.used}
    except ResourceLimit:
        raise  # Exhaustion remains inconclusive, never a provider-format error.
    except PreparationError as error:
        return {"failure": error.diagnostic, "work": budget.used}
    except (ValueError, TypeError, KeyError, ADMError) as error:
        code = "invalid_fields" if isinstance(error, ValidationError) else "invalid_value"
        if isinstance(error, ValidationError) and stage["name"] == "envelope":
            first = error.errors(include_url=False, include_input=False, include_context=False)[0]["loc"]
            if task.get("reply_format") in {
                ASSESSED_TEMPORAL_PROFILE,
                ASSESSED_LEGACY_PROFILE,
                REUSE_TEMPORAL_PROFILE,
                REUSE_LEGACY_PROFILE,
                COVERED_TEMPORAL_PROFILE,
                COVERED_LEGACY_PROFILE,
                MEASURED_TEMPORAL_PROFILE,
                MEASURED_LEGACY_PROFILE,
            } and (not first or first[0] != "plan"):
                stage["name"] = "assessment"
            if first and first[0] == "condition_coverage":
                stage["name"] = "condition_coverage"
            if first and first[0] == "plan":
                stage["name"] = "plan"
                for field, section in (
                    ("types", "types"),
                    ("interfaces", "interfaces"),
                    ("material", "sources"),
                    ("source_projection", "sources"),
                    ("evidence_scope", "sources"),
                    ("aliases", "vocabulary"),
                    ("parameters", "vocabulary"),
                    ("value_aliases", "vocabulary"),
                ):
                    if field in first:
                        stage["name"] = section
                        break
        if isinstance(error, ADMError):
            code = error.code
        return {"failure": diagnostic(stage["name"], code, error), "work": budget.used}


def check_reply(task, budget, model, vocabulary, base, stage):
    text = task["provider_text"]
    if len(text.encode()) > 98304:
        raise PreparationError("wire", "reply_too_large")
    value = decode(text.encode())
    stage["name"] = "envelope"
    bindings = None
    assessment = None
    coverage = None
    capacity = None
    reviewed = task.get("reply_format") in {MEASURED_TEMPORAL_PROFILE, MEASURED_LEGACY_PROFILE}
    if reviewed:
        from .preparation_review import capacity_assessment

        temporal = task["reply_format"] == MEASURED_TEMPORAL_PROFILE
        value = (
            (MeasuredTemporalReply if temporal else MeasuredLegacyReply).model_validate(value).model_dump()
        )
        # Check envelope consistency before processing a non-authoritative probe.
        normalize_assessment(value, task["input_ids"])
        capacity = capacity_assessment(value.pop("capacity_candidate"), value, model, budget)
        coverage = value.pop("condition_coverage")
        fmt = REUSE_TEMPORAL_PROFILE if temporal else REUSE_LEGACY_PROFILE
        value["profile"] = fmt
        task = {**task, "reply_format": fmt}
    if task.get("reply_format") in {COVERED_TEMPORAL_PROFILE, COVERED_LEGACY_PROFILE}:
        covered_schema = (
            CoveredTemporalReply if task["reply_format"] == COVERED_TEMPORAL_PROFILE else CoveredLegacyReply
        )
        stage["name"] = "envelope"
        value = covered_schema.model_validate(value).model_dump()
        coverage = value.pop("condition_coverage")
        fmt = (
            REUSE_TEMPORAL_PROFILE
            if task["reply_format"] == COVERED_TEMPORAL_PROFILE
            else REUSE_LEGACY_PROFILE
        )
        value["profile"] = fmt
        task = {**task, "reply_format": fmt}
        stage["name"] = "envelope"
    reuse = task.get("reply_format") in {REUSE_TEMPORAL_PROFILE, REUSE_LEGACY_PROFILE}
    if task.get("reply_format") in {
        ASSESSED_TEMPORAL_PROFILE,
        ASSESSED_LEGACY_PROFILE,
        REUSE_TEMPORAL_PROFILE,
        REUSE_LEGACY_PROFILE,
    }:
        schema = {
            ASSESSED_TEMPORAL_PROFILE: AssessedTemporalReply,
            ASSESSED_LEGACY_PROFILE: AssessedLegacyReply,
            REUSE_TEMPORAL_PROFILE: ReaffirmingTemporalReply,
            REUSE_LEGACY_PROFILE: ReaffirmingLegacyReply,
        }[task["reply_format"]]
        value = schema.model_validate(value).model_dump()
        assessment = normalize_assessment(value, task["input_ids"])
        if assessment["status"] != "ready":
            if capacity is not None:
                assessment["assessment"]["capacity_assessment"] = capacity
                if all(i["kind"] == "resource_limit" for i in value["unsupported_capabilities"]):
                    assessment["assessment"]["kind"] = "representation_unresolved"
                    assessment["message"] = (
                        "The candidate's locally measured input-checking lower bound exceeds remaining work; "
                        "a smaller faithful representation is needed. This is not a limit of every representation."
                        if capacity["status"] == "candidate_lower_bound_exceeded"
                        else "Preparation left the representation unresolved. The provider's claimed capacity "
                        "excess is not locally established. No learning or publication started."
                    )
            return {"reply": assessment, "work": budget.used}
        # Adapt only the checked outer envelope. Ready plans follow the existing
        # validators below; neither their grammar nor semantic checks change.
        fmt = (
            TEMPORAL_PROFILE
            if task["reply_format"] in {ASSESSED_TEMPORAL_PROFILE, REUSE_TEMPORAL_PROFILE}
            else PROFILE
        )
        task = {**task, "reply_format": fmt}
        value = {"profile": fmt, "status": "ready", "message": value["message"], "plan": value["plan"]}
        stage["name"] = "envelope"
    if task.get("reply_format") in {PROFILE, MATERIAL_PROFILE, SHARED_PROFILE, TEMPORAL_PROFILE}:
        schema = {
            PROFILE: WireReply,
            MATERIAL_PROFILE: SelectedReply,
            SHARED_PROFILE: SharedReply,
            TEMPORAL_PROFILE: TemporalReply,
        }[task["reply_format"]]
        if not reuse:
            value = schema.model_validate(value).model_dump()
        if (value["status"] == "ready") != (value["plan"] is not None):
            raise PreparationError("envelope", "status_plan_mismatch")
        reply = {"status": value["status"], "message": value["message"], "plan_json": None}
        if assessment:
            reply["assessment"] = assessment["assessment"]
        if reply["status"] != "ready":
            return {"reply": reply, "work": budget.used}
        stage["name"] = "plan"
        if task["reply_format"] in {SHARED_PROFILE, TEMPORAL_PROFILE}:
            stage["name"] = "sources"
            expand_shared_projection(
                value["plan"],
                "evidence_scope" if task["reply_format"] == TEMPORAL_PROFILE else "source_projection",
            )
        if task["reply_format"] in {MATERIAL_PROFILE, SHARED_PROFILE, TEMPORAL_PROFILE}:
            bindings = bind_plan(value["plan"], task.get("material_manifest"))
        value = local_plan(value["plan"], budget)
    elif task.get("reply_format") is None:
        # Only recorded/in-flight legacy contracts use the historical envelope.
        reply = Reply.model_validate(value).model_dump()
        if reply["status"] != "ready":
            return {"reply": reply, "work": budget.used}
        stage["name"] = "plan_json"
        value = decode(reply["plan_json"].encode())
    else:
        raise PreparationError("envelope", "unsupported_format")
    stage["name"] = "plan"
    check_tree(value)
    temporal = task.get("reply_format") == TEMPORAL_PROFILE
    schema = (
        (ReaffirmingTemporalPlan if temporal else ReaffirmingPlan)
        if reuse
        else (TemporalPlan if temporal else Plan)
    )
    if reuse or temporal:
        value["profile"] = schema.model_fields["profile"].default
    plan = schema.model_validate(value).model_dump()
    from ..work_limits import captured, check

    policy = captured(task)
    check("teaching_objectives", len(plan["children"]), policy.teach_objectives, scope="preparation")
    for child in plan["children"]:
        check(
            "authored_interfaces",
            len(child["interfaces"] or child.get("reuse_symbols", [])),
            policy.teach_interfaces,
            scope="preparation",
        )
    stage["name"] = "dependencies"
    retained = preserve_dependents(model, plan, budget)
    from .reaffirmation import headers as reuse_headers
    from .reaffirmation import pins

    reaffirmed = pins(model, plan, budget)
    allowed = set(task["input_ids"])
    proposed, contracts, used = {}, [], set()
    accepted = model.document()["declarations"]
    occupied = set(accepted) | {s for c in plan["children"] for s in c["interfaces"]}
    for child_index, child in enumerate(plan["children"]):
        budget.tick()
        stage["name"] = "inputs"
        ids = set(child["input_ids"])
        if not ids <= allowed or len(ids) != len(child["input_ids"]):
            raise ValueError("Child evidence must reference exact supplied owner turns")
        used |= ids
        stage["name"] = "interfaces"
        contract = validate_contract(
            {
                "profile": "adm-acquisition/1",
                "required_symbols": list(child["interfaces"] or reaffirmed[child_index]),
                "allowed_helpers": helper_names(task, child, child_index, occupied, policy.teach_interfaces),
                "interfaces": child["interfaces"] or reuse_headers(model, reaffirmed[child_index]),
                "allowed_retractions": [],
                "max_declarations": policy.teach_interfaces,
                "max_bytes": policy.acquisition_bytes,
            }
        )
        headers = interfaces(contract)
        if child["kind"] == "reaffirmation":
            contracts.append(contract)
            continue
        for symbol, header in headers.items():
            if header["kind"] == "presentation":
                raise ValueError("Algebraic presentation synthesis requires explicit local design")
            if symbol in proposed:
                raise ValueError("Children must not propose competing interfaces")
            if symbol in accepted and child["kind"] != "correction":
                raise ValueError("Existing symbols need an explicit correction objective")
            proposed[symbol] = header
        contracts.append(contract if headers else None)
    stage["name"] = "inputs"
    if used != allowed:
        raise ValueError("Every supplied intention/material turn must remain linked to a child")
    stage["name"] = "dependencies"
    owners = {symbol: i for i, child in enumerate(plan["children"]) for symbol in child["interfaces"]}
    dependencies = []
    for i, child in enumerate(plan["children"]):
        dependencies.append(
            sorted(
                {
                    owners[ref]
                    for h in child["interfaces"].values()
                    for ref in declaration_references(h)
                    if ref in owners and owners[ref] != i
                }
            )
        )

    def visit(i, path):
        budget.tick()
        if i in path:
            raise ValueError("Child interface dependencies are cyclic")
        for parent in dependencies[i]:
            visit(parent, path | {i})

    for i in range(len(dependencies)):
        visit(i, set())
    stage["name"] = "types"
    view = Headers(model, proposed, budget)
    coverage_report = None
    if coverage is not None:
        stage["name"] = "condition_coverage"
        coverage_report = check_coverage(
            coverage,
            plan,
            task.get("owner_inputs", []),
            view,
            model,
            budget,
            materials=task.get("supplied_material", []),
        )
        if reviewed:
            from .preparation_review import check_contrasts

            check_contrasts(coverage, plan, budget)
            coverage_report["contrast_checks"] = "isolated_named_input_variation_and_different_results"
    representation = None
    if task.get("representation_profile") in REPRESENTATION_PROFILES:
        stage["name"] = "representation"
        representation = check_feasibility(
            plan,
            view,
            budget,
            profile=task["representation_profile"],
            reject=not task.get("defer_representation_capacity", False),
        )
    stage["name"] = "vocabulary"
    # Existing labels may become obsolete under explicitly revised interfaces.
    # Reconcile only inherited metadata; new provider proposals stay strict.
    vocabulary, _ = effective_vocabulary(view, vocabulary, budget)
    merged = {k: {**vocabulary[k], **plan["vocabulary"][k]} for k in vocabulary}
    validate_vocabulary(view, merged, budget)
    # Retain only this bounded authored delta in the durable plan. Existing
    # language registries remain independently owned and are reconciled at use.
    stage["name"] = "requirements"
    if plan["requirements"] is not None:
        additions = validate_policy(plan["requirements"], budget=budget)
        old_ids = {c["contract_id"] for c in base["requirements"]["contracts"]}
        if any(c["contract_id"] in old_ids for c in additions["contracts"]):
            raise ValueError("Proposed requirements cannot replace existing owner contracts")
        for c in additions["contracts"]:
            if not set(c["required_symbols"]) <= set(view.declarations):
                raise ValueError("Proposed requirement references an unknown interface")
        plan["requirements"] = thaw(additions)
    return {
        "reply": {**reply, "plan_json": None},
        **({"preparation_review_profile": "adm-preparation-review/1"} if reviewed else {}),
        "plan": plan,
        **({"material_bindings": bindings} if bindings is not None else {}),
        **({"representation_assessment": representation} if representation is not None else {}),
        **({"condition_coverage": coverage_report} if coverage_report is not None else {}),
        "contracts": contracts,
        "dependencies": dependencies,
        "preserve_declarations": retained,
        "preservation_profile": "adm-local-preservation/1",
        "vocabulary_profile": "adm-vocabulary-delta/1",
        "reaffirm_declarations": reaffirmed,
        "owner_requirements_digest": digest(encode(base["requirements"])),
        "work": budget.used,
    }
