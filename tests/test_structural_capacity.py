import io
import json

import pytest

from awm_adm.engine.artifacts import digest
from awm_adm.engine.budget import Budget
from awm_adm.engine.data import encode, read_json
from awm_adm.engine.errors import InvalidIR, ResourceLimit
from awm_adm.engine.model import admit
from awm_adm.engine.structural import canonical_chunks, canonical_digest, read_structure


def test_stream_encoding_matches_canonical_bytes_without_changing_hashes():
    samples = [
        {},
        [],
        {"z": ["x", None, True, 12, -1], "a": {"escape": '\n"\\', "unicode": "温度🌍"}},
        {"profile": "finite-v0", "checker": "adm-finite/0.1", "declarations": {"x.y": "sha256:" + "a" * 64}},
    ]
    for value in samples:
        assert b"".join(canonical_chunks(value)) == encode(value)
        assert canonical_digest(value) == digest(encode(value))


def test_large_theory_structure_is_not_a_large_leaf_allowance():
    value = {
        "profile": "finite-v0",
        "checker": "adm-finite/0.1",
        "declarations": {f"item.n{i:05d}": "sha256:" + f"{i:064x}" for i in range(65536)},
    }
    raw = encode(value)
    with pytest.raises(ResourceLimit):
        read_json(raw)
    assert read_structure(io.BytesIO(raw), "theory") == value
    with pytest.raises(InvalidIR, match="Unknown"):
        read_structure(raw, "evidence")
    value["declarations"]["item.extra"] = "sha256:" + "a" * 64
    with pytest.raises(ResourceLimit, match="entry"):
        read_structure(encode(value), "theory")


@pytest.mark.parametrize(
    "raw",
    [
        b'{"checker":"adm-finite/0.1","declarations":{"a.x":"1","a.x":"2"},"profile":"finite-v0"}',
        b'{"checker":"adm-finite/0.1","declarations":{"b.x":"1","a.x":"2"},"profile":"finite-v0"}',
        b'{"checker":"adm-finite/0.1","declarations":{},"profile":"finite-v0"}null',
        b'{"checker":"adm-finite/0.1","declarations":{',
    ],
)
def test_structural_parser_refuses_duplicates_order_truncation_and_trailing_bytes(raw):
    with pytest.raises(InvalidIR):
        read_structure(raw, "theory")


def test_chunk_boundaries_and_leaf_limits_still_apply():
    class Tiny(io.BytesIO):
        def read(self, n=-1):
            return super().read(min(n, 7))

    value = {
        "artifact_kind": "snapshot_provenance",
        "declarations": {"a.b": "sha256:" + "0" * 64},
        "lineage": [],
        "theory_version": "sha256:" + "1" * 64,
    }
    assert read_structure(Tiny(encode(value)), "snapshot_provenance") == value
    value["declarations"]["a.b"] = list(range(20001))
    with pytest.raises(ResourceLimit, match="syntax"):
        read_structure(encode(value), "snapshot_provenance")


def test_aggregate_model_uses_same_leaf_checks_and_same_theory_hash():
    declaration = {
        "kind": "function",
        "params": {},
        "returns": {"kind": "int", "min": 0, "max": 1},
        "body": {"op": "literal", "value": 1},
    }
    doc = {"profile": "finite-v0", "declarations": {"value.one": declaration}}
    small = admit(json.dumps(doc)).model
    assert admit(doc).model.version == small.version
    assert small.declaration("value.one") == declaration
    copy = small.declaration("value.one")
    copy["body"]["value"] = 0
    assert small.declaration("value.one") == declaration
    many = {"profile": "finite-v0", "declarations": {f"item.n{i}": declaration for i in range(3000)}}
    result = admit(many, budget=Budget(max_work=1000000, max_seconds=30))
    assert result.status == "accepted"
    assert result.model.call("item.n2999", {})["value"] == 1
    with pytest.raises(ResourceLimit):
        read_json(encode(many))
    many["declarations"]["item.bad"] = {
        "kind": "function",
        "params": {},
        "returns": {"kind": "bool"},
        "body": {"op": "literal", "value": 1},
    }
    assert admit(many, budget=Budget(max_work=1000000, max_seconds=30)).status == "rejected"
