"""Recheck exact accepted dependent bodies in an ordinary private candidate."""

from ..engine import construction
from ..engine.acquisition import AcquisitionError
from ..engine.artifacts import digest
from ..engine.data import encode
from ..engine.structural import canonical_digest

PROFILE = "adm-local-preservation/1"


def expand_bound(package, checked, expected, budget):
    """Reconstruct a source candidate's receiver-owned dependency closure."""
    from ..engine.admission import dependent_closure
    from ..engine.candidates import unpack
    from ..engine.data import read_json, thaw

    base = checked["model"]
    envelope, blobs, _, _ = unpack(package)
    authored = {
        proposal["symbol"]: thaw(read_json(blobs[proposal["artifact"]]))["body"]
        for proposal in envelope["proposals"]
    }
    reverse = {key: symbol for symbol, key in base.index.items()}
    roots = {s for s, body in authored.items() if s in base.index and body != base.declaration(s)}
    roots.update(reverse[key] for key in envelope["retractions"])
    retained = dependent_closure(base, roots, budget) - authored.keys()
    if binding(base, retained) != expected:
        raise AcquisitionError("Source preservation closure differs from its pinned base")
    return expand(package, checked, {s: base.declaration(s) for s in retained}, budget)


def binding(base, retained):
    return {
        "profile": PROFILE,
        "base_theory": base.version,
        "count": len(retained),
        "digest": canonical_digest({s: base.declaration_digest(s) for s in retained}),
        "meaning": "Exact accepted bodies resolved locally; none is authored by the provider. Full admission is still required.",
    }


def expand(package, checked, retained, budget):
    """Resolve a large pinned closure after dispatch, outside provider/draft bounds."""
    from ..engine.candidates import build_candidate, unpack
    from ..engine.data import read_json, thaw
    from ..teaching.intent import retain_support

    envelope, blobs, _, _ = unpack(package)
    declarations, support = {}, {}
    for proposal in envelope["proposals"]:
        budget.tick()
        wrapper = thaw(read_json(blobs[proposal["artifact"]]))
        declarations[proposal["symbol"]] = wrapper["body"]
        support[proposal["symbol"]] = wrapper["evidence"]
    overlap = set(declarations) & set(retained)
    if overlap:
        # Pre-upgrade complete packages are still checked, never expanded twice.
        if overlap != set(retained) or any(declarations[s] != retained[s] for s in retained):
            raise AcquisitionError("Candidate disagrees with pinned preserved definitions")
        return package
    sources = [
        thaw(read_json(blobs[e["digest"]])) for e in envelope["attachments"] if e["role"] == "evidence"
    ]
    declarations, sources, support = assemble(declarations, retained, sources, support, checked["model"])
    sources, support = retain_support(checked, retained, sources, support)
    reverse = {key: name for name, key in checked["model"].index.items()}
    return build_candidate(
        checked["model"],
        declarations,
        candidate_id=envelope["candidate_id"],
        evidence=sources,
        retractions=[reverse[key] for key in envelope["retractions"]],
        addressed_gaps=envelope["addressed_gaps"],
        evidence_by_symbol=support,
        local=True,
    )


def bodies(body, base, contract, budget):
    pinned = body["task"].get("preserve_declarations", {})
    local = body["task"].get("preservation_profile") == PROFILE
    if not isinstance(pinned, dict) or len(pinned) > (65536 if local else 32):
        raise AcquisitionError("Invalid dependent preservation bindings")
    result = {}
    index = base.index
    for symbol, expected in pinned.items():
        budget.tick()
        if (
            symbol not in index
            or index[symbol] != expected
            or (not local and symbol not in contract["required_symbols"])
            or (local and symbol in contract["required_symbols"])
        ):
            raise AcquisitionError("Preserved declaration is not bound to the construction base")
        declaration = base.declaration(symbol)
        slots = construction.SLOTS[declaration["kind"]]
        if not local and contract["interfaces"].get(symbol) != {
            k: v for k, v in declaration.items() if k not in slots
        }:
            raise AcquisitionError("Preserved declaration interface changed")
        result[symbol] = declaration
    return result


def assemble(declarations, retained, sources, support, base):
    """Local closure is independent of the provider's authored-interface budget."""
    if set(declarations) & set(retained):
        raise AcquisitionError("Provider output overlaps pinned unchanged definitions")
    if not retained:
        return declarations, sources, support
    note = {
        "artifact_kind": "evidence",
        "evidence_kind": "observation",
        "origin": "awm-adm:dependency-preservation",
        "scope": "Recorded reuse of exact accepted syntax; local revalidation is required. No external truth or proof is imported.",
        "content": {
            "base_theory": base.version,
            "preserved_count": len(retained),
            "preserved_digest": canonical_digest({s: base.declaration_digest(s) for s in retained}),
        },
    }
    support = dict(support or {})
    note_digest = digest(encode(note))
    for symbol in retained:
        support[symbol] = [note_digest]
    return {**declarations, **retained}, [*sources, note], support


def selected_model(base, contract, budget, *, dependencies=()):
    """Complete prerequisite closure, without unrelated accepted bodies on the wire."""
    from ..engine.errors import ResourceLimit
    from ..engine.model import PROFILE as MODEL_PROFILE
    from ..engine.model import declaration_references

    index = base.index
    pending = set(contract["required_symbols"]) | set(dependencies)
    for header in contract["interfaces"].values():
        pending.update(declaration_references(header))
    selected = set()
    while pending:
        budget.tick()
        symbol = pending.pop()
        if symbol in selected or symbol not in index:
            continue
        selected.add(symbol)
        if len(selected) > 256:
            raise ResourceLimit(
                "Selected provider prerequisite closure exceeds 256 declarations; narrow the authored objective"
            )
        pending.update(base.dependencies(symbol))
    return {
        "profile": MODEL_PROFILE,
        "declarations": {s: base.declaration(s) for s in sorted(selected)},
    }, {
        "selection": "complete_prerequisite_closure",
        "model_complete": len(selected) == len(index),
        "selected_count": len(selected),
        "accepted_count": len(index),
        "validation_scope": "The receiver rechecks the full accepted model and preserved dependents locally.",
    }


def seed(draft, retained, base, contract, budget):
    if not retained:
        return draft
    evidence = {
        "artifact_kind": "evidence",
        "evidence_kind": "provider_statement",
        "origin": "awm-adm:dependency-preservation",
        "scope": "Reuse of accepted syntax, checked anew; not empirical evidence or an imported proof.",
        "content": {
            "base_theory": base.version,
            "declarations": {s: base.declaration_digest(s) for s in retained},
        },
    }
    definitions = {
        symbol: {slot: declaration.get(slot) for slot in construction.SLOTS[declaration["kind"]]}
        for symbol, declaration in retained.items()
        if construction.SLOTS[declaration["kind"]]
    }
    return construction.merge(
        draft,
        {
            "draft": {"definitions": definitions, "declarations": {}, "discard": [], "retractions": []},
            "evidence": [evidence],
        },
        contract,
        budget,
    )


def check(draft, retained):
    for symbol, declaration in retained.items():
        if draft["declarations"].get(symbol) != declaration or symbol in draft["retractions"]:
            raise AcquisitionError("Unrequested dependent definitions must remain unchanged", symbol=symbol)
