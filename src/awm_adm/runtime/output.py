"""Private, reserved snapshot output; never a public filesystem-path protocol."""

import os
import shutil
import weakref
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from uuid import uuid4

from ..engine.streams import StreamPackage, open_archive, write
from .protocol import RuntimeFault

MARKER = "$adm_snapshot_output"
SINK = ContextVar("adm_snapshot_sink", default=None)
REGISTRY_SINK = ContextVar("adm_registry_sink", default=None)


def registry_output(value, budget):
    from ..capacity.registries import identity

    if identity(value)[1] <= 262144:
        return value
    if REGISTRY_SINK.get() is None:
        raise RuntimeFault("representation_required", "Use owned registry output for large language metadata")
    return REGISTRY_SINK.get()(value, budget)


def required(store, task):
    from .handles import ArchiveHandle, SnapshotHandle, encode_task
    from .protocol import dumps

    if task.get("operation") == "language_reconcile_vocabulary":
        return True
    # New candidate/evidence bytes can grow a small base past the inline
    # transport boundary. Decide from the proposed input as well as the base.
    if len(dumps(encode_task(task))) > 262144:
        return True
    base = task.get("snapshot")
    if isinstance(base, ArchiveHandle):
        return True
    if isinstance(base, SnapshotHandle):
        import sqlite3

        from .protocol import loads

        with sqlite3.connect(Path(base.path).as_uri() + "?mode=ro", uri=True) as db:
            row = db.execute("SELECT payload FROM revisions WHERE id=?", (base.revision,)).fetchone()
            if row is None:
                raise RuntimeFault("stale_context", "Pinned output base is missing")
            ref = loads(row[0])
            count, size = db.execute(
                "SELECT count(*),coalesce(sum(bytes),0) FROM model_inventories WHERE manifest=?",
                (ref["manifest"],),
            ).fetchone()
            return count > 3500 or size > 2_000_000
    # Small complete JSON inputs are already bounded by the metadata transport.
    return base is not None and len(__import__("json").dumps(base)) > 2_000_000


def reconcile(store):
    """Discard only abandoned private compute outputs under exclusive ownership.

    These are never authoritative and cannot authorize a repeat of any provider
    call. Durable uploads/exports have different purposes and remain untouched.
    """
    from ..capacity.reservations import Reservations

    reservations = Reservations(store)
    for item in reservations.held():
        if item["purpose"] != "compute_output":
            continue
        root = store.root / "staging" / (item["model"] or "installation") / item["id"]
        if any(p.is_symlink() for p in (root, root.parent, root.parent.parent)):
            raise RuntimeFault("invalid_data_path", "Abandoned output directory is linked")
        if root.exists():
            shutil.rmtree(root)
        reservations.release(item["id"])


class StagedSnapshot(StreamPackage):
    def __init__(self, package, features, release):
        super().__init__(package.manifest, package.files)
        object.__setattr__(self, "features", features)
        object.__setattr__(self, "_release", weakref.finalize(self, release))

    def close(self):
        self._release()


class OutputStage:
    def __init__(self, store, model, policy, *, prepare_publication=False):
        from ..capacity.reservations import Reservations

        self.store, self.policy, self.model = store, policy, model
        self.prepare_publication = prepare_publication
        self.reservations = Reservations(store)
        self.id = "compute-" + str(uuid4())
        self.root = store.root / "staging" / (model or "installation") / self.id
        self.reservations.acquire(
            self.id, model, "compute_output", policy.snapshot_archive_bytes + 65536, policy
        )
        try:
            self.root.mkdir(parents=True, mode=0o700, exist_ok=False)
            if any(p.is_symlink() for p in (self.root, self.root.parent, self.root.parent.parent)):
                raise RuntimeFault("invalid_data_path", "Private output directory is linked")
            stat = self.root.stat()
            self.descriptor = {
                "path": str(self.root),
                "device": stat.st_dev,
                "inode": stat.st_ino,
                "payload_limit": policy.snapshot_payload_bytes,
                "archive_limit": policy.snapshot_archive_bytes,
            }
        except BaseException:
            self.close()
            raise

    def close(self):
        if self.root.exists() and not self.root.is_symlink():
            shutil.rmtree(self.root)
        self.reservations.release(self.id)

    def decode(self, value, *, budget=None):
        used = False

        def walk(item):
            nonlocal used
            if isinstance(item, dict) and "$adm_registry_output" in item:
                import hashlib
                import json

                from ..capacity.registries import stage_owned

                if (
                    used
                    or set(item) != {"$adm_registry_output", "digest", "bytes"}
                    or item["$adm_registry_output"] != "language.json"
                    or self.model is None
                ):
                    raise RuntimeFault("invalid_result", "Invalid owned language output")
                used = True
                path = self.root / "language.json"
                size = self.reservations.materialized(self.id, path)
                if size != item["bytes"] or size > self.policy.snapshot_archive_bytes:
                    raise RuntimeFault("invalid_result", "Language output byte count differs")
                with path.open("rb") as source:
                    if "sha256:" + hashlib.file_digest(source, "sha256").hexdigest() != item["digest"]:
                        raise RuntimeFault("invalid_result", "Language output failed its digest")
                    source.seek(0)
                    value = json.load(source)
                ref = stage_owned(
                    self.store, self.model, "language", value, policy=self.policy, budget=budget
                )
                self.close()
                return ref
            if isinstance(item, dict) and MARKER in item:
                if used or set(item) != {MARKER, "features"} or item[MARKER] != "snapshot.adm":
                    raise RuntimeFault("invalid_result", "Invalid owned snapshot output")
                used = True
                path = self.root / "snapshot.adm"
                self.reservations.materialized(self.id, path)
                package, metadata = open_archive(
                    path,
                    budget=budget,
                    payload_limit=self.policy.snapshot_payload_bytes,
                    archive_limit=self.policy.snapshot_archive_bytes,
                )
                if metadata["required_features"] != item["features"]:
                    raise RuntimeFault("invalid_result", "Output feature binding differs")
                result = StagedSnapshot(package, item["features"], self.close)
                if self.prepare_publication and self.model is not None:
                    from ..capacity.staging import stage_snapshot

                    reference = stage_snapshot(
                        self.store, self.model, package, item["features"], self.policy, budget
                    )
                    object.__setattr__(
                        result, "stored_reference", (self.store, self.model, reference, self.policy)
                    )
                return result
            if isinstance(item, dict):
                return {k: walk(v) for k, v in item.items()}
            if isinstance(item, list):
                return [walk(v) for v in item]
            return item

        try:
            result = walk(value)
            if not used:
                self.close()
            return result
        except BaseException:
            self.close()
            raise


@contextmanager
def sink(descriptor):
    """Only the supervisor's private envelope installs an output capability."""
    used = False

    def emit(package, features, budget):
        nonlocal used
        if used:
            raise RuntimeFault("resource_exhausted", "One computation may publish one snapshot")
        path = Path(descriptor["path"])
        stat = path.stat()
        if path.is_symlink() or (stat.st_dev, stat.st_ino) != (descriptor["device"], descriptor["inode"]):
            raise RuntimeFault("invalid_data_path", "Owned output directory changed")
        target = path / "snapshot.adm"
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "wb") as output:
            write(
                package,
                output,
                features=features,
                budget=budget,
                payload_limit=descriptor["payload_limit"],
                archive_limit=descriptor["archive_limit"],
            )
            output.flush()
            os.fsync(output.fileno())
        target.chmod(0o400)
        used = True
        return {MARKER: "snapshot.adm", "features": features}

    token = SINK.set(emit if descriptor else None)

    def emit_registry(value, budget):
        import hashlib

        from ..engine.structural import MAX_STRUCTURE_BYTES, canonical_chunks

        nonlocal used
        if used:
            raise RuntimeFault("invalid_result", "One computation may stage one large result")
        path = Path(descriptor["path"])
        stat = path.stat()
        if path.is_symlink() or (stat.st_dev, stat.st_ino) != (descriptor["device"], descriptor["inode"]):
            raise RuntimeFault("invalid_data_path", "Owned output directory changed")
        fd = os.open(path / "language.json", os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
        hasher, size = hashlib.sha256(), 0
        with os.fdopen(fd, "wb") as output:
            for chunk in canonical_chunks(value):
                budget.tick()
                size += len(chunk)
                if size > min(MAX_STRUCTURE_BYTES, descriptor["archive_limit"]):
                    raise RuntimeFault(
                        "capacity_exceeded", "Checked language output exceeds its reserved capacity"
                    )
                output.write(chunk)
                hasher.update(chunk)
            output.flush()
            os.fsync(output.fileno())
        used = True
        return {
            "$adm_registry_output": "language.json",
            "digest": "sha256:" + hasher.hexdigest(),
            "bytes": size,
        }

    registry_token = REGISTRY_SINK.set(emit_registry if descriptor else None)
    try:
        yield
    finally:
        SINK.reset(token)
        REGISTRY_SINK.reset(registry_token)
