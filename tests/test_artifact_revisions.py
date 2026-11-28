import hashlib
import sqlite3
from pathlib import Path

import pytest

from awm_adm.capacity.artifacts import REFERENCE, ArtifactRepository, extend, migrate_snapshots
from awm_adm.engine import read_snapshot
from awm_adm.runtime.protocol import RuntimeFault, dumps, loads, pack

FIXTURES = Path(__file__).parent / "fixtures/v1/reference"


def legacy_store(path):
    db = sqlite3.connect(path, isolation_level=None)
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("CREATE TABLE versions(root TEXT PRIMARY KEY,payload BLOB,digest TEXT)")
    db.execute("CREATE TABLE revisions(id TEXT PRIMARY KEY,payload BLOB,digest TEXT)")
    originals = {}
    for i, fixture in enumerate(sorted(FIXTURES.glob("*.adm"))):
        payload = dumps(pack(read_snapshot(fixture)))
        checksum = hashlib.sha256(payload).hexdigest()
        key = str(i)
        originals[key] = payload
        db.execute("INSERT INTO versions VALUES(?,?,?)", (key, payload, checksum))
        for n in range(3):
            db.execute("INSERT INTO revisions VALUES(?,?,?)", (f"{key}-{n}", payload, checksum))
    return db, originals


def test_revisions_deduplicate_exact_bytes_and_round_trip_all_reference_snapshots(tmp_path):
    db, originals = legacy_store(tmp_path / "history.db")
    migrate_snapshots(db)
    repo = ArtifactRepository(db)
    for row in db.execute("SELECT id,payload,digest FROM revisions"):
        key, raw, checksum = row
        assert loads(raw)["profile"] == REFERENCE
        assert dumps(repo.snapshot(raw, checksum)) == originals[key.split("-")[0]]
    counts = db.execute("SELECT count(*),sum(bytes) FROM model_artifacts").fetchone()
    # Adding a retained revision with identical support stores no artifact bytes.
    reference = repo.save(loads(originals["0"]))
    for i in range(1025):
        raw = dumps(reference)
        db.execute("INSERT INTO revisions VALUES(?,?,?)", (f"mode-{i}", raw, hashlib.sha256(raw).hexdigest()))
    assert db.execute("SELECT count(*),sum(bytes) FROM model_artifacts").fetchone() == counts
    migrate_snapshots(db)
    assert db.execute("SELECT count(*),sum(bytes) FROM model_artifacts").fetchone() == counts
    assert db.execute("SELECT count(*) FROM artifact_conversion").fetchone()[0] == 0
    db.close()


def test_interrupted_conversion_retains_all_old_payloads_until_verified_cutover(tmp_path):
    path = tmp_path / "history.db"
    db, originals = legacy_store(path)
    before = list(db.execute("SELECT * FROM revisions ORDER BY id"))

    def stop(*args):
        raise RuntimeError("authored interruption")

    with pytest.raises(RuntimeError, match="authored"):
        migrate_snapshots(db, stop)
    assert list(db.execute("SELECT * FROM revisions ORDER BY id")) == before
    assert db.execute("SELECT count(*) FROM artifact_conversion").fetchone()[0] == 1
    db.close()
    db = sqlite3.connect(path, isolation_level=None)
    migrate_snapshots(db)
    for key, raw, checksum in db.execute("SELECT * FROM versions"):
        assert dumps(ArtifactRepository(db).snapshot(raw, checksum)) == originals[key]
    db.close()


def test_damaged_staging_never_replaces_original_revision(tmp_path):
    db, _ = legacy_store(tmp_path / "history.db")
    before = list(db.execute("SELECT * FROM versions ORDER BY root"))

    def stop(*args):
        raise RuntimeError("stop")

    with pytest.raises(RuntimeError):
        migrate_snapshots(db, stop)
    key, raw = db.execute("SELECT digest,payload FROM model_artifacts LIMIT 1").fetchone()
    db.execute("UPDATE model_artifacts SET payload=? WHERE digest=?", (b"x" * len(raw), key))
    with pytest.raises(RuntimeFault, match="digest"):
        migrate_snapshots(db)
    assert list(db.execute("SELECT * FROM versions ORDER BY root")) == before
    db.close()


def test_missing_or_corrupt_artifacts_never_look_like_empty_knowledge(tmp_path):
    db, originals = legacy_store(tmp_path / "history.db")
    extend(db)
    repo = ArtifactRepository(db)
    ref = repo.save(loads(originals["0"]))
    db.execute("DELETE FROM model_inventories WHERE manifest=?", (ref["manifest"],))
    # Derived inventory is not authority: reconstruct exact retained bytes.
    assert dumps(repo.resolve(ref)) == originals["0"]
    key, raw = db.execute("SELECT digest,payload FROM model_artifacts LIMIT 1").fetchone()
    db.execute("UPDATE model_artifacts SET payload=? WHERE digest=?", (b"x" * len(raw), key))
    with pytest.raises(RuntimeFault, match="digest"):
        repo.resolve(ref)
    db.close()


def test_reference_is_not_an_external_snapshot_input(tmp_path):
    db = sqlite3.connect(tmp_path / "artifacts.db")
    extend(db)
    with pytest.raises(RuntimeFault, match="not a portable"):
        ArtifactRepository(db).save({"profile": REFERENCE, "manifest": "forged", "envelope": None})
    db.close()


def test_owned_migration_reserves_headroom_and_preserves_old_authority_on_failure(tmp_path):
    from types import SimpleNamespace
    from unittest.mock import patch

    from awm_adm.capacity.policy import CapacityViolation
    from awm_adm.capacity.reservations import Reservations
    from awm_adm.runtime.service import Runtime

    from .test_application import configuration

    config = configuration(tmp_path / "service")
    runtime = Runtime(config, start_scheduler=False)
    key = runtime.create("Upgrade fixture")["id"]
    before = runtime.store.info(key)
    with runtime.store.db(key) as db:
        for table, identity in (("versions", "root"), ("revisions", "id")):
            for row in db.execute(f"SELECT {identity},payload,digest FROM {table}").fetchall():
                raw = dumps(ArtifactRepository(db).snapshot(row[1], row[2]))
                db.execute(
                    f"UPDATE {table} SET payload=?,digest=? WHERE {identity}=?",
                    (raw, hashlib.sha256(raw).hexdigest(), row[0]),
                )
        db.execute("PRAGMA user_version=19")
    runtime.close()
    with patch("awm_adm.capacity.reservations.shutil.disk_usage", return_value=SimpleNamespace(free=1)):
        with pytest.raises(CapacityViolation):
            Runtime(config, start_scheduler=False)
    with sqlite3.connect(Path(config.server.data_dir) / (key + ".db")) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 19
        assert all(
            loads(r[0]).get("profile") != REFERENCE for r in db.execute("SELECT payload FROM revisions")
        )
    recovered = Runtime(config, start_scheduler=False)
    try:
        assert recovered.store.info(key) == before
        assert not Reservations(recovered.store).held()
        with recovered.store.db() as db:
            assert (
                db.execute("SELECT count(*) FROM maintenance_jobs WHERE status='completed'").fetchone()[0]
                >= 1
            )
    finally:
        recovered.close()


def test_restart_reconstructs_lost_indexes_more_than_once_without_changing_knowledge(tmp_path):
    from awm_adm.runtime.service import Runtime

    from .test_application import configuration

    config = configuration(tmp_path / "service")
    runtime = Runtime(config, start_scheduler=False)
    key = runtime.create("Reconstruction fixture")["id"]
    original = runtime.store.info(key)
    for _ in range(3):
        with runtime.store.db(key) as db:
            db.execute("DELETE FROM model_index_status")
        runtime.close()
        runtime = Runtime(config, start_scheduler=False)
        assert runtime.store.info(key) == original
        with runtime.store.artifact_view(key) as view:
            assert view.page()["complete"] is True
    runtime.close()
