"""Stage immutable artifacts/indexes before the short authority-changing commit."""

import io
import sqlite3
import time
from threading import Lock
from uuid import uuid4

from ..engine.artifact_views import SnapshotFiles
from ..engine.artifacts import digest
from ..engine.structural import read_structure
from ..runtime.protocol import RuntimeFault
from .artifacts import REFERENCE, STREAM_CONTEXT, ArtifactRepository
from .reservations import Reservations


def stage_snapshot(store, model, package, features, policy, budget):
    # Immutable staging for one model is serialized independently of the short
    # publication/read lock. Two jobs cannot interleave the same derived index.
    with store.lock:
        if not hasattr(store, "_staging_locks"):
            store._staging_locks = {}
        lock = store._staging_locks.setdefault(model, Lock())
    while not lock.acquire(timeout=0.1):
        budget.tick()
    try:
        return _stage_snapshot(store, model, package, features, policy, budget)
    finally:
        lock.release()


def _stage_snapshot(store, model, package, features, policy, budget):
    from ..runtime.storage import APPLICATION_ID, migrate
    from .views import INDEX_VERSION, rebuild_context, rebuild_steps

    manifest = read_structure(package.manifest, "snapshot_manifest")
    manifest_id = digest(package.manifest)
    path = store._path(model)
    # Creation still has a durable registry intent. Empty staging has no active
    # state and cannot turn that intent into a serving model.
    with store.db(model, create=store.info(model)["status"] == "creating") as db:
        migrate(db, "instance")
        reference = {
            "profile": REFERENCE,
            "manifest": manifest_id,
            "envelope": {"profile": STREAM_CONTEXT, "required_features": list(features)},
        }
        status = db.execute(
            "SELECT version FROM model_index_status WHERE manifest=?", (manifest_id,)
        ).fetchone()
        if status and status[0] == INDEX_VERSION:
            return reference
        existing = set(r[0] for r in db.execute("SELECT digest FROM model_artifacts"))
        needed = sum(e["bytes"] for e in manifest["files"] if e["digest"] not in existing)
        if manifest_id not in existing:
            needed += len(package.manifest)
    identity = "publication-" + str(uuid4())
    reservations = Reservations(store)
    reservations.acquire(
        identity, model, "artifact_publication", needed * 2 + len(manifest["files"]) * 1024 + 65536, policy
    )
    connection = None
    try:
        stat = path.stat()
        connection = sqlite3.connect(path, isolation_level=None, timeout=2)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA trusted_schema=OFF")
        connection.execute("PRAGMA synchronous=FULL")
        connection.execute("PRAGMA wal_autocheckpoint=1024")
        connection.execute(f"PRAGMA max_page_count={policy.model_storage_bytes // 4096}")
        if connection.execute("PRAGMA application_id").fetchone()[0] != APPLICATION_ID:
            raise RuntimeFault("foreign_store", "Publication staging requires an owned model")
        repo = ArtifactRepository(connection)

        def fence():
            store.info(model)
            current = path.stat()
            if path.is_symlink() or (current.st_dev, current.st_ino) != (stat.st_dev, stat.st_ino):
                raise RuntimeFault("gone", "Staging model was replaced")
            budget.tick()

        rows = manifest["files"]

        def batches(entries):
            batch, size = [], 0
            for entry in entries:
                if batch and (len(batch) >= 64 or size + entry["bytes"] > 4_194_304):
                    yield batch
                    batch, size = [], 0
                batch.append(entry)
                size += entry["bytes"]
            if batch:
                yield batch

        for batch in batches(rows):
            with store.lock, store.transaction(connection):
                fence()
                for e in batch:
                    budget.tick()
                    with (
                        package.files.open(e["path"])
                        if isinstance(package.files, SnapshotFiles)
                        else io.BytesIO(package.files[e["path"]])
                    ) as source:
                        repo.put_stream(e["digest"], e["bytes"], source)
            # Let waiting status/read requests take the fence between bounded
            # commits. Reacquiring an RLock in a tight loop can starve them.
            time.sleep(0)
        with store.lock, store.transaction(connection):
            fence()
            repo.put(package.manifest)
            connection.execute("DELETE FROM model_inventories WHERE manifest=?", (manifest_id,))
            connection.execute("DELETE FROM model_index_status WHERE manifest=?", (manifest_id,))
        for offset in range(0, len(rows), 256):
            with store.lock, store.transaction(connection):
                fence()
                connection.executemany(
                    "INSERT INTO model_inventories VALUES(?,?,?,?,?,?)",
                    (
                        (manifest_id, i, e["digest"], e["role"], e["path"], e["bytes"])
                        for i, e in enumerate(rows[offset : offset + 256], offset)
                    ),
                )
            time.sleep(0)
        prepared = rebuild_context(connection, manifest_id)
        steps = rebuild_steps(connection, manifest_id, prepared=prepared)
        complete = False
        while not complete:
            with store.lock, store.transaction(connection):
                fence()
                slice_started = time.monotonic()
                for _ in range(128):
                    budget.tick()
                    try:
                        next(steps)
                    except StopIteration:
                        complete = True
                        break
                    if time.monotonic() - slice_started >= 0.05:
                        break
            time.sleep(0)
        return reference
    finally:
        try:
            if connection is not None:
                connection.close()
        finally:
            reservations.release(identity)
