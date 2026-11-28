"""Portable byte framing with unchanged cold semantic admission."""

import io
from pathlib import Path

import pytest

from awm_adm.engine import Budget, validate_snapshot
from awm_adm.engine.errors import InvalidIR, ResourceLimit
from awm_adm.engine.snapshots import read_snapshot
from awm_adm.engine.streams import MAGIC, read, write
from awm_adm.runtime.protocol import temporal_features

FIXTURES = sorted(Path("tests/fixtures/v1/reference").glob("*.adm"))


@pytest.mark.parametrize("fixture", FIXTURES)
def test_exact_legacy_bytes_roots_and_cold_outcomes(fixture, tmp_path):
    package = read_snapshot(fixture)
    old = validate_snapshot(package)
    output = io.BytesIO()
    info = write(package, output, features=temporal_features(package))
    assert info["bytes"] == len(output.getvalue())
    output.seek(0)
    with read(output, staging_parent=tmp_path) as (restored, metadata):
        assert restored.manifest == package.manifest
        assert dict(restored.files) == dict(package.files)
        checked = validate_snapshot(restored, budget=Budget(10000000, 60))
        assert checked["model"].version == old["model"].version
        assert checked["support"] == old["support"]
        assert checked["conformance"] == old["conformance"]
    assert list(tmp_path.iterdir()) == []


def example():
    package = read_snapshot(FIXTURES[0])
    output = io.BytesIO()
    write(package, output, features=temporal_features(package))
    return output.getvalue()


@pytest.mark.parametrize(
    "mutation", ["magic", "header", "digest", "payload", "checksum", "trailing", "truncated"]
)
def test_invalid_framing_never_leaves_staged_files(mutation, tmp_path):
    raw = bytearray(example())
    import struct

    start = len(MAGIC) + 8 + struct.unpack(">Q", raw[len(MAGIC) : len(MAGIC) + 8])[0]
    if mutation == "magic":
        raw[0] ^= 1
    elif mutation == "header":
        raw[len(MAGIC) : len(MAGIC) + 8] = b"\xff" * 8
    elif mutation == "digest":
        raw[start + 1] ^= 1
    elif mutation == "payload":
        raw[start + 41] ^= 1
    elif mutation == "checksum":
        raw[-1] ^= 1
    elif mutation == "trailing":
        raw += b"x"
    else:
        raw = raw[:-20]
    with pytest.raises((InvalidIR, ResourceLimit)):
        with read(io.BytesIO(raw), staging_parent=tmp_path):
            pytest.fail("Invalid bytes accepted")
    assert list(tmp_path.iterdir()) == []


def test_independent_exact_byte_bounds(tmp_path):
    raw = example()
    with read(io.BytesIO(raw), staging_parent=tmp_path) as (_, meta):
        payload = meta["payload_bytes"]
    with read(io.BytesIO(raw), staging_parent=tmp_path, payload_limit=payload, archive_limit=len(raw)):
        pass
    for bounds in ({"payload_limit": payload - 1}, {"archive_limit": len(raw) - 1}):
        with pytest.raises(ResourceLimit):
            with read(io.BytesIO(raw), staging_parent=tmp_path, **bounds):
                pass
    assert list(tmp_path.iterdir()) == []


def test_owned_archive_windows_keep_independent_offsets_and_detect_replacement(tmp_path):
    from awm_adm.engine.streams import open_archive

    path = tmp_path / "owned.adm"
    path.write_bytes(example())
    package, _ = open_archive(path)
    a, b = list(package.files)[:2]
    expected_a, expected_b = package.files[a], package.files[b]
    with package.files.open(a) as first, package.files.open(b) as second:
        prefix = first.read(5)
        assert second.read() == expected_b
        assert prefix + first.read() == expected_a
        assert first.read() == b""
    replacement = tmp_path / "other.adm"
    replacement.write_bytes(path.read_bytes())
    replacement.replace(path)
    with pytest.raises(InvalidIR, match="replaced"):
        package.files[a]


def test_checked_service_clone_preserves_report_without_artifact_count_growth():
    import json

    from awm_adm.engine import Instance

    original = Instance({"profile": "finite-v0", "declarations": {}}).export_snapshot()
    manifest = json.loads(original.manifest)
    restored = Instance.restore(original, retain_snapshot_report=True)
    copied = restored.export_snapshot(large=True)
    current = json.loads(copied.manifest)
    assert len(copied.files) == len(original.files)
    assert current["admission_root"] == manifest["admission_root"]
    assert current["source_instance_id"] != manifest["source_instance_id"]
    checked = validate_snapshot(copied)
    assert checked["model"].version == manifest["theory_root"]
    assert len(checked["lineage"]) == len(validate_snapshot(original)["lineage"]) + 1


def test_checked_restore_revalidates_and_does_not_reuse_report_after_theory_change():
    import json
    from unittest.mock import patch

    from awm_adm.engine import Instance
    from awm_adm.engine.errors import Rejected

    from .test_instance import constant, publish

    original = Instance({"profile": "finite-v0", "declarations": {}}).export_snapshot()
    # Even the service's exact-report retention path must perform cold validation.
    with patch("awm_adm.engine.snapshots.validate_snapshot", side_effect=Rejected("cold rejection")):
        with pytest.raises(Rejected, match="cold rejection"):
            Instance.restore(original, retain_snapshot_report=True)
    restored = Instance.restore(original, retain_snapshot_report=True)
    assert publish(restored, {"site.capacity": constant(2)})["status"] == "accepted"
    changed = restored.export_snapshot(large=True)
    before, after = json.loads(original.manifest), json.loads(changed.manifest)
    assert after["theory_root"] != before["theory_root"]
    assert after["admission_root"] != before["admission_root"]
    assert validate_snapshot(changed)["model"].version == after["theory_root"]
