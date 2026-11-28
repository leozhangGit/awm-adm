import io
import sqlite3

import pytest

from awm_adm.capacity.artifacts import ArtifactRepository, extend
from awm_adm.engine import Budget, Instance, validate_snapshot
from awm_adm.engine.artifacts import digest
from awm_adm.engine.errors import ResourceLimit
from awm_adm.engine.streams import read, write
from awm_adm.runtime.protocol import RuntimeFault


def model(count):
    return {
        "profile": "finite-v0",
        "declarations": {
            f"sample.flag{i:05d}": {
                "kind": "function",
                "params": {},
                "returns": {"kind": "bool"},
                "body": {"op": "literal", "value": True},
            }
            for i in range(count)
        },
    }


def budget():
    return Budget(100_000_000, 120)


def test_large_closure_streams_through_cas_and_cold_validation(tmp_path):
    instance = Instance(model(2048), budget=budget())
    with pytest.raises(ResourceLimit):
        instance.export_snapshot(budget=budget())
    package = instance.export_snapshot(large=True, budget=budget())
    assert len(package.files) > 4096
    db = sqlite3.connect(tmp_path / "model.db", isolation_level=None)
    extend(db)
    repo = ArtifactRepository(db)
    db.execute("BEGIN IMMEDIATE")
    ref = repo.save_package(package)
    db.commit()
    with pytest.raises(RuntimeFault) as error:
        repo.resolve(ref)
    assert error.value.code == "representation_required"
    owned = repo.package(ref)
    checked = validate_snapshot(owned, budget=budget())
    assert checked["model"].version == instance.model.version
    assert checked["model"].call("sample.flag02047", {})["value"] is True
    # Count/retention reads use inventory bytes, without fetching all payloads.
    assert checked["blobs"].total_bytes() == sum(len(v) for v in package.files.values())
    out = io.BytesIO()
    write(owned, out, budget=budget())
    out.seek(0)
    with read(out, staging_parent=tmp_path, budget=budget()) as (imported, _):
        restored = Instance.restore(imported, budget=budget())
        assert restored.model.version == instance.model.version
        assert restored._support == instance._support
        assert restored.model.call("sample.flag00000", {})["value"] is True
        assert restored.export_snapshot(large=True, budget=budget()).files
    db.close()


def test_stream_insert_rolls_back_bad_digest_and_preserves_existing_bytes(tmp_path):
    db = sqlite3.connect(tmp_path / "model.db", isolation_level=None)
    extend(db)
    repo = ArtifactRepository(db)
    raw = b"a" * 1_000_000
    key = digest(raw)
    with pytest.raises(RuntimeFault):
        repo.put_stream(key, len(raw), io.BytesIO(b"b" * len(raw)))
    assert db.execute("SELECT count(*) FROM model_artifacts").fetchone()[0] == 0
    repo.put_stream(key, len(raw), io.BytesIO(raw))
    with pytest.raises(RuntimeFault):
        repo.put_stream(key, len(raw), io.BytesIO(b"b" * len(raw)))
    assert repo.get(key) == raw
    assert db.execute("SELECT count(*) FROM model_artifacts").fetchone()[0] == 1
    db.close()
