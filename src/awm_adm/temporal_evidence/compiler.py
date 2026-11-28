"""Typed evidence to ordinary finite candidates, with checked dependency preservation."""

from ..engine import build_candidate
from ..engine.admission import dependent_closure
from ..engine.artifacts import digest
from ..engine.data import encode, read_json, thaw
from .diagnostics import UnsupportedTemporal
from .identity import address, descriptor_key, relation, resolve
from .models import BINDING, Catalog, Claim
from .reader import symbol_for


def project(task, checked, budget, existing):
    from ..sources.compute import declaration, evidence

    p = Catalog.model_validate(task["policy"]["projection"]).model_dump()
    descriptors = {s["symbol"]: s for s in p["predicates"]}
    definitions, artifacts, support, cells = {}, {}, {}, {}
    prospective = []
    retractions = set()
    for row in task["claims"]:
        budget.tick()
        f = Claim.model_validate(row["claim"]).model_dump()
        s = descriptors.get(f["predicate"])
        if s is None or f["entity_id"] not in p["entities"]:
            raise ValueError("Held temporal claim cannot publish")
        selected, reason = resolve({**p, "predicates": [s], "entities": [f["entity_id"]]}, f)
        if reason or f["status"] != "candidate":
            raise ValueError("Held temporal claim cannot publish")
        source = row["source"]
        record = source["record"]
        raw = source["content"].encode()
        span = f["source"]
        if (
            digest(raw) != record["content_digest"]
            or any(span[k] != record[k] for k in ("source_id", "item_id", "version_id", "content_digest"))
            or not 0 <= span["start_byte"] < span["end_byte"] <= len(raw)
        ):
            raise ValueError("Temporal claim does not bind its original source")
        raw[: span["start_byte"]].decode()
        raw[span["start_byte"] : span["end_byte"]].decode()
        raw[span["end_byte"] :].decode()
        matches = []
        for prior in [*existing.values(), *prospective]:
            budget.tick()
            if prior["claim"]["predicate"] == f["predicate"] and prior["series"] != s:
                raise UnsupportedTemporal("descriptor_revision")
            r = relation(f, s, prior["claim"], prior["series"])
            if r == "same":
                matches.append(prior)
            if r == "overlap" and f["value"] != prior["claim"]["value"]:
                if task["context"]["mode"] != "backward" or prior.get("proposed"):
                    raise UnsupportedTemporal("partial_scope_revision")
                retractions.add(prior["symbol"])
        if len(matches) > 1:
            raise UnsupportedTemporal("ambiguous_identity")
        if matches and matches[0].get("proposed"):
            raise UnsupportedTemporal("duplicate_address")
        symbol = matches[0]["symbol"] if matches else symbol_for(p["namespace"], f, s)
        if symbol in checked["model"].index and symbol not in existing:
            raise ValueError("Temporal symbol collides with an unrelated declaration")
        bridge = None
        if matches:
            prior = matches[0]
            if prior.get("legacy"):
                bridge = {k: prior["legacy"][k] for k in ("projection", "cell")}
            else:
                bridge = prior.get("legacy_bridge")
        snote = evidence({"profile": "awm-adm-source-evidence/1", **source})
        skey = digest(encode(snote))
        artifacts[skey] = snote
        note = evidence(
            {
                "profile": BINDING,
                "projection": {**p, "entities": [f["entity_id"]], "predicates": [s], "cells": selected},
                "claim": f,
                "cell": selected[0],
                "descriptor_digest": descriptor_key(s),
                "address": address(f, s),
                "source_evidence": skey,
                "evidence_group": row["evidence_group"],
                "legacy_bridge": bridge,
            }
        )
        nkey = digest(encode(note))
        artifacts[nkey] = note
        definitions[symbol] = declaration(p, f)
        support[symbol] = [skey, nkey]
        cells[symbol] = {"claim": f["claim_id"], "version": row["version_key"]}
        prospective.append({"symbol": symbol, "claim": f, "series": s, "proposed": True})
    if len((set(existing) - retractions) | set(cells)) > max(len(existing), task["max_facts"]):
        raise ValueError("Combined temporal fact limit exceeded")
    before = checked["model"].declarations_view
    roots = {s for s, d in definitions.items() if s in before and encode(before[s]) != encode(d)}
    preserved = dependent_closure(checked["model"], roots | retractions, budget) - definitions.keys()
    local_preservation = None
    if len(preserved) > 32:
        from ..learning.preservation import binding

        local_preservation = binding(checked["model"], preserved)
    for symbol in sorted(preserved) if local_preservation is None else ():
        budget.tick()
        # Retain the exact body and exact prior evidence; the kernel rechecks its new dependencies.
        definitions[symbol] = thaw(before[symbol])
        origin = thaw(read_json(checked["blobs"][checked["support"][symbol]]))
        support[symbol] = list(origin["evidence"])
        for key in origin["evidence"]:
            artifacts[key] = thaw(read_json(checked["blobs"][key]))
    from ..teaching.intent import attach as attach_intent

    sources, support = attach_intent(
        task.get("teaching_intent"), definitions, preserved, list(artifacts.values()), support
    )
    package = build_candidate(
        checked["model"],
        definitions,
        candidate_id=task["candidate_id"],
        evidence=sources,
        evidence_by_symbol=support,
        retractions=sorted(retractions),
    )
    from ..learning.compute import transport

    return {
        "package": transport(package),
        "preview": definitions,
        "cells": cells,
        **({"local_preservation": local_preservation} if local_preservation else {}),
        "work": budget.used,
    }
