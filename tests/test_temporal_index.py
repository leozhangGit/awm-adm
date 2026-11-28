"""Indexed consistency compared with the retained exhaustive semantics."""

from copy import deepcopy
from itertools import combinations, product
from random import Random

from awm_adm.engine.budget import Budget
from awm_adm.engine.errors import InvalidIR
from awm_adm.temporal_evidence.identity import property_key, relation
from awm_adm.temporal_evidence.reader import validate_consistency


def entry(kind="instant", start="1", end=None, value=0, legacy=False, **kw):
    return {
        "series": {"symbol": "test.value", "unit": "units", **kw},
        "legacy": {} if legacy else None,
        "claim": {
            "entity_id": "subject",
            "predicate": "test.value",
            "value": {"kind": "integer", "value": value},
            "temporal_scope": {"kind": kind, "effective_from": start, "effective_to": end},
            "source": {"version": "a"},
            "reported_time": {"kind": "instant", "effective_from": "9"},
        },
    }


def exhaustive(rows):
    for a, b in combinations(rows, 2):
        if a["legacy"] is not None and b["legacy"] is not None:
            continue
        if a["claim"]["predicate"] == b["claim"]["predicate"] and a["series"] != b["series"]:
            return False
        if property_key(a["claim"], a["series"]) == property_key(b["claim"], b["series"]):
            if relation(a["claim"], a["series"], b["claim"], b["series"]) in ("same", "overlap"):
                if a["claim"]["value"] != b["claim"]["value"]:
                    return False
    return True


def indexed(rows, work=1000000):
    budget = Budget(work, 20)
    try:
        validate_consistency(dict(enumerate(rows)), budget)
        return True
    except InvalidIR:
        return False


def test_all_small_scope_pairs_and_legacy_combinations():
    scopes = [("instant", str(x), None) for x in range(4)]
    scopes += [
        (kind, str(x), str(y))
        for kind in ("validity", "period_value", "occurrence")
        for x in range(4)
        for y in range(x + 1, 5)
    ]
    for a, b, legacy_a, legacy_b in product(scopes, scopes, (False, True), (False, True)):
        rows = [entry(*a, value=0, legacy=legacy_a), entry(*b, value=1, legacy=legacy_b)]
        assert indexed(rows) == exhaustive(rows), rows
        assert indexed(rows[::-1]) == exhaustive(rows), rows


def test_random_mixed_groups_reports_occurrences_and_descriptors():
    random = Random(101)
    for _ in range(600):
        rows = []
        for i in range(random.randrange(2, 16)):
            kind = random.choice(["instant", "validity", "period_value", "occurrence"])
            start = random.randrange(4)
            e = entry(
                kind,
                str(start),
                str(start + random.randrange(1, 4)) if kind != "instant" else None,
                random.randrange(3),
                random.choice([False, True]),
                statement_level=random.choice(["direct", "reported"]),
            )
            e["claim"]["entity_id"] = str(random.randrange(3))
            e["claim"]["source"]["version"] = str(random.randrange(2))
            e["claim"]["reported_time"]["kind"] = random.choice(["instant", "window"])
            e["claim"]["reported_time"]["effective_to"] = "A"
            if random.choice([False, True]):
                e["claim"]["occurrence_id"] = str(random.randrange(2))
            rows.append(e)
        assert indexed(rows) == exhaustive(rows)
        random.shuffle(rows)
        assert indexed(rows) == exhaustive(rows)


def test_descriptor_disagreement_is_global_even_across_subjects():
    a, b = entry(), entry(unit="other")
    b["claim"]["entity_id"] = "another"
    assert not indexed([a, b])
    a["legacy"] = b["legacy"] = {}
    assert indexed([a, b])


def test_unrelated_and_disjoint_facts_have_linear_work():
    rows = []
    for i in range(65536):
        e = entry(start=f"{i:08}")
        rows.append(e)
    assert indexed(rows, 65536 * 4)
    for i, e in enumerate(rows):
        e["claim"]["entity_id"] = str(i)
    assert indexed(rows, 65536 * 4)


def test_half_open_endpoint_and_unknown_occurrence_are_not_conflicts():
    assert indexed([entry("validity", "1", "2"), entry("instant", "2", value=1)])
    a, b = entry("occurrence", "1", "2"), entry("occurrence", "1", "2", value=1)
    b["claim"]["source"]["version"] = "b"
    assert indexed([a, b])
    b = deepcopy(a)
    b["claim"]["value"]["value"] = 1
    assert not indexed([a, b])


def test_dense_equal_values_and_legacy_only_groups_are_bounded():
    rows = [entry("validity", "1", "9", legacy=bool(i % 2)) for i in range(65536)]
    assert indexed(rows, 65536 * 5)
    # Distinct legacy descriptors remain exempt even with an unrelated modern group.
    rows = [entry("validity", "1", "9", value=i, legacy=True) for i in range(65536)]
    other = entry()
    other["claim"]["entity_id"] = "elsewhere"
    rows.append(other)
    assert indexed(rows, 65536 * 4)
