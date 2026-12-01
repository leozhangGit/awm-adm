"""Sparse catalog limits, safe diagnostics and bounded provider context."""

import re

from ..runtime.protocol import RuntimeFault

PREDICATES = 65_536
CONTEXT_PREDICATES = 256


class CatalogCapacity(RuntimeFault):
    def __init__(self, existing, proposed, shared, merged, limit=PREDICATES):
        super().__init__(
            "catalog_capacity_exceeded",
            f"The combined evidence catalog needs {merged} predicates; its limit is {limit}. "
            "Existing knowledge is unchanged. Splitting the same additions does not reduce this total.",
        )
        self.diagnostic = {
            "code": self.code,
            "stage": "catalog_extension",
            "message": str(self),
            "resource": "predicates",
            "existing": existing,
            "proposed": proposed,
            "shared": shared,
            "required": merged,
            "limit": limit,
        }


def check_capacity(a, b, merged):
    if len(merged) > PREDICATES:
        existing, proposed = len(a["predicates"]), len(b["predicates"])
        raise CatalogCapacity(existing, proposed, existing + proposed - len(merged), len(merged))


def check_growth(current, proposed, limit):
    """A lower operating limit never invalidates retained knowledge or equal coverage."""
    if not proposed:
        return
    existing = {p["symbol"] for p in (current or {}).get("predicates", [])}
    future = {p["symbol"] for p in proposed["predicates"]}
    if len(future) > max(limit, len(existing)):
        raise CatalogCapacity(len(existing), len(future), len(existing & future), len(future), limit)


def context_window(catalog, text, *, max_bytes=262144):
    """Retrieval hint only. Never changes validation coverage or claims completeness."""
    from ..engine.artifacts import digest
    from ..runtime.protocol import dumps

    predicates = catalog["predicates"]
    fields = [f for f in ("predicates", "entities", "cells") if isinstance(catalog.get(f), list)]
    if all(len(catalog[f]) <= CONTEXT_PREDICATES for f in fields) and len(dumps(catalog)) <= max_bytes:
        return catalog, {"complete": True, "total_predicates": len(predicates)}
    words = set(re.findall(r"[\w]+", text.casefold()))

    def rank(p):
        terms = set(re.findall(r"[\w]+", (p["symbol"] + " " + p.get("meaning", "")).casefold()))
        return (-len(words & terms), p["symbol"])

    selected = {k: v for k, v in catalog.items() if k not in fields}
    used = len(dumps(selected)) + min(4096, max_bytes // 4)
    counts = {}
    for field in fields:
        values = (
            sorted(catalog[field], key=rank)
            if field == "predicates"
            else sorted(
                catalog[field],
                key=lambda v: (-len(words & set(re.findall(r"[\w]+", str(v).casefold()))), str(v)),
            )
        )
        selected[field] = []
        for value in values[:CONTEXT_PREDICATES]:
            size = len(dumps(value)) + 1
            if used + size > max_bytes:
                continue
            selected[field].append(value)
            used += size
        counts[field] = {"available": len(values), "selected": len(selected[field])}
    return selected, {
        "complete": False,
        "total_predicates": len(predicates),
        "included_predicates": len(selected["predicates"]),
        "collections": counts,
        "selected_digest": digest(dumps(selected)),
        "filter_digest": digest(dumps({"text": text})),
        "selection": "lexical_relevance",
        "warning": "This is a partial retrieval hint, not exhaustive knowledge. Absence here does not establish absence from the model. Reuse exact known identities; clarify an uncertain identity instead of inventing a synonym.",
    }


def extraction_catalog(catalog, selected, *, external):
    """Explicit working set, checked against pinned policy; never guess source coverage."""
    if selected is not None:
        if len(set(selected)) != len(selected):
            raise RuntimeFault("invalid_input", "Catalog selection contains duplicate predicates")
        available = {p["symbol"]: p for p in catalog["predicates"]}
        if not set(selected) <= available.keys():
            raise RuntimeFault("invalid_input", "Catalog selection names an unknown predicate")
        return {**catalog, "predicates": [available[s] for s in selected]}
    if external and len(catalog["predicates"]) > CONTEXT_PREDICATES:
        raise RuntimeFault(
            "needs_specification",
            "Select up to 256 catalog predicates for this extraction. The accumulated catalog is larger; no source was silently omitted or provider call dispatched.",
        )
    return catalog


def source_context(policy, text, *, max_bytes=262144):
    """Bound interpretation metadata; the complete pinned policy still checks publication."""
    from ..engine.artifacts import digest
    from ..runtime.protocol import dumps

    result = dict(policy)
    projection = policy.get("projection")
    if projection:
        result["projection"], result["catalog_selection"] = context_window(
            projection, text, max_bytes=max_bytes
        )
    sources = policy.get("sources", [])
    if len(sources) > CONTEXT_PREDICATES or len(dumps(sources)) > max_bytes:
        words = set(re.findall(r"[\w]+", text.casefold()))
        ranked = sorted(
            sources,
            key=lambda p: (-len(words & set(re.findall(r"[\w]+", str(p).casefold()))), p["source_id"]),
        )
        chosen, used = [], min(4096, max_bytes // 4)
        for source in ranked[:CONTEXT_PREDICATES]:
            size = len(dumps(source)) + 1
            if used + size <= max_bytes:
                chosen.append(source)
                used += size
        result["sources"] = chosen
        result["source_selection"] = {
            "complete": False,
            "available": len(sources),
            "selected": len(chosen),
            "source_ids": [s["source_id"] for s in chosen],
            "selected_digest": digest(dumps(chosen)),
            "filter_digest": digest(dumps({"text": text})),
            "warning": "Partial retrieval hint only. Omitted source permissions remain in the pinned policy; omission never authorizes a new permission or means that a source is absent.",
        }
    return result
