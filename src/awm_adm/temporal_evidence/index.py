"""Exact candidate-pair indexing for unchanged temporal relation semantics."""

import heapq
from collections import defaultdict

from ..engine.artifacts import digest
from ..engine.data import encode
from ..engine.errors import InvalidIR
from .identity import address, property_key, relation, scope_key


def _bucket(entry):
    fact, series = entry["claim"], entry["series"]
    key = [property_key(fact, series)]
    if series.get("statement_level") == "reported":
        anchor = fact["reported_time"]
        key.append({k: anchor.get(k) for k in ("kind", "effective_from", "effective_to")})
        if anchor["kind"] == "window":
            key.append(fact.get("occurrence_id") or digest(encode(fact["source"])))
    return encode(key)


def related_pairs(entries, budget):
    """Enumerate every pair that can be same/overlap, never a lexical subset."""
    descriptors = {}
    groups = defaultdict(list)
    for entry in entries:
        budget.tick()
        symbol = entry["claim"]["predicate"]
        nonlegacy = entry.get("legacy") is None
        encoded = encode(entry["series"])
        if symbol in descriptors:
            first, varied, had_new = descriptors[symbol]
            if (nonlegacy or had_new) and (varied or encoded != first):
                raise InvalidIR("Conflicting semantic descriptors for one predicate")
            descriptors[symbol] = (first, varied or encoded != first, had_new or nonlegacy)
        else:
            descriptors[symbol] = (encoded, False, nonlegacy)
        groups[_bucket(entry)].append(entry)
    for rows in groups.values():
        if all(e.get("legacy") is not None for e in rows):
            continue
        same = defaultdict(list)
        intervals = []
        for entry in rows:
            fact, series = entry["claim"], entry["series"]
            scope = fact["temporal_scope"]
            if scope["kind"] == "occurrence":
                same[("occurrence", address(fact, series))].append(entry)
            elif scope["kind"] == "period_value":
                same[("period_value", scope_key(scope))].append(entry)
            else:
                intervals.append(entry)
        for bucket in same.values():
            representatives = {False: {}, True: {}}
            for entry in bucket:
                budget.tick()
                new = entry.get("legacy") is None
                value = encode(entry["claim"]["value"])
                for side in (False, True) if new else (True,):
                    for other, previous in representatives[side].items():
                        budget.tick()
                        if other != value:
                            yield entry, previous
                representatives[new][value] = entry
        intervals.sort(
            key=lambda e: (
                e["claim"]["temporal_scope"]["effective_from"],
                e["claim"]["temporal_scope"]["kind"] == "instant",
            )
        )
        active, expiry = {False: {}, True: {}}, []
        points = {False: {}, True: {}}
        previous_time = None
        for i, entry in enumerate(intervals):
            budget.tick()
            scope = entry["claim"]["temporal_scope"]
            start = scope["effective_from"]
            while expiry and expiry[0][0] <= start:
                budget.tick()
                _, identity, side, value = heapq.heappop(expiry)
                bucket = active[side][value]
                del bucket[identity]
                if not bucket:
                    del active[side][value]
            if start != previous_time:
                points = {False: {}, True: {}}
                previous_time = start
            new, value = entry.get("legacy") is None, encode(entry["claim"]["value"])
            for side in (False, True) if new else (True,):
                for other, bucket in active[side].items():
                    budget.tick()
                    if other != value:
                        yield entry, next(iter(bucket.values()))
                if scope["kind"] == "instant":
                    for other, previous in points[side].items():
                        budget.tick()
                        if other != value:
                            yield entry, previous
            if scope["kind"] == "instant":
                points[new][value] = entry
            else:
                active[new].setdefault(value, {})[i] = entry
                heapq.heappush(expiry, (scope["effective_to"], i, new, value))


def validate(entries, budget):
    for a, b in related_pairs(entries.values(), budget):
        r = relation(a["claim"], a["series"], b["claim"], b["series"])
        if r in ("same", "overlap") and a["claim"]["value"] != b["claim"]["value"]:
            raise InvalidIR("Conflicting temporal assertions in accepted support")
