"""Receiver-created read-only snapshot handles across the compute boundary.

Public JSON cannot choose a path or manufacture a handle. Only the supervisor
encodes this Python type; reserved marker keys in ordinary input are refused.
Every child opens the exact owned database inode and verifies the pinned row.
"""

import hashlib
import sqlite3
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path

from .protocol import RuntimeFault, loads

MARKER = "$adm_owned_snapshot"
PROFILE = "adm-compute-handles/1"


@dataclass(frozen=True)
class SnapshotHandle:
    path: str
    device: int
    inode: int
    revision: str
    row_digest: str

    @classmethod
    def create(cls, path, revision, row_digest):
        path = Path(path)
        if path.is_symlink():
            raise RuntimeFault("invalid_data_path", "Model snapshot path is linked")
        stat = path.stat()
        return cls(str(path.absolute()), stat.st_dev, stat.st_ino, revision, row_digest)


@dataclass(frozen=True)
class RegistryHandle:
    path: str
    device: int
    inode: int
    reference: dict
    field: str | None = None


@dataclass(frozen=True)
class ArchiveHandle:
    path: str
    device: int
    inode: int
    bytes: int

    @classmethod
    def create(cls, path):
        path = Path(path)
        if path.is_symlink():
            raise RuntimeFault("invalid_data_path", "Snapshot archive is linked")
        stat = path.stat()
        return cls(str(path.absolute()), stat.st_dev, stat.st_ino, stat.st_size)


def registry_handle(store, model, kind, value, *, field=None, maintenance=None):
    """Stage only large internal metadata; no public path/reference is accepted."""
    from ..capacity.registries import identity, stage_owned

    wrapped = {field: value} if field else value
    size = identity(wrapped)[1]
    if size <= 262144:
        return value
    path = store._path(model)
    reference = stage_owned(store, model, kind, wrapped, maintenance=maintenance)
    stat = path.stat()
    return RegistryHandle(str(path.absolute()), stat.st_dev, stat.st_ino, reference, field)


def encode_task(task):
    handles = []

    def walk(value):
        if type(value) in (SnapshotHandle, RegistryHandle, ArchiveHandle):
            index = len(handles)
            handles.append(
                {
                    **value.__dict__,
                    "type": {
                        SnapshotHandle: "snapshot",
                        RegistryHandle: "registry",
                        ArchiveHandle: "archive",
                    }[type(value)],
                }
            )
            return {MARKER: index}
        if isinstance(value, dict):
            if MARKER in value or "$adm_snapshot_output" in value or "$adm_registry_output" in value:
                raise RuntimeFault("invalid_input", "A public document cannot supply a compute handle")
            return {k: walk(v) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [walk(v) for v in value]
        return value

    payload = walk(task)
    return {"profile": PROFILE, "task": payload, "handles": handles}


@contextmanager
def decode_task(envelope, *, budget=None):
    from ..capacity.artifacts import ArtifactRepository
    from .storage import APPLICATION_ID, SCHEMA_VERSION

    if (
        not isinstance(envelope, dict)
        or set(envelope) not in ({"profile", "task", "handles"}, {"profile", "task", "handles", "output"})
        or envelope["profile"] != PROFILE
        or not isinstance(envelope["handles"], list)
        or len(envelope["handles"]) > 8
    ):
        raise RuntimeFault("invalid_input", "Invalid private compute envelope")
    with ExitStack() as stack:
        packages = []
        for entry in envelope["handles"]:
            entry = dict(entry)
            kind = entry.pop("type", "snapshot")
            if kind not in {"snapshot", "registry", "archive"}:
                raise RuntimeFault("invalid_input", "Unknown private handle type")
            handle = {"snapshot": SnapshotHandle, "registry": RegistryHandle, "archive": ArchiveHandle}[kind](
                **entry
            )
            path = Path(handle.path)
            if path.is_symlink() or not path.is_file():
                raise RuntimeFault("gone", "Pinned snapshot store is no longer available")
            stat = path.stat()
            if (stat.st_dev, stat.st_ino) != (handle.device, handle.inode):
                raise RuntimeFault("stale_context", "Pinned snapshot store was replaced")
            if kind == "archive":
                from ..engine.streams import open_archive

                if stat.st_size != handle.bytes:
                    raise RuntimeFault("stale_context", "Owned snapshot archive changed")
                package, _ = open_archive(path, budget=budget)
                packages.append(package)
                continue
            db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, isolation_level=None)
            stack.callback(db.close)
            db.execute("PRAGMA query_only=ON")
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("BEGIN")
            if (
                db.execute("PRAGMA application_id").fetchone()[0] != APPLICATION_ID
                or db.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION
            ):
                raise RuntimeFault("unsupported_store", "Compute handle requires an owned current store")
            if kind == "registry":
                from ..capacity.registries import resolve

                value = resolve(db, handle.reference)
                packages.append(value[handle.field] if handle.field else value)
                continue
            row = db.execute("SELECT payload,digest FROM revisions WHERE id=?", (handle.revision,)).fetchone()
            if row is None or row[1] != handle.row_digest or hashlib.sha256(row[0]).hexdigest() != row[1]:
                raise RuntimeFault("stale_context", "Pinned snapshot reference changed")
            reference = loads(row[0])
            packages.append(ArtifactRepository(db).package(reference))

        def walk(value):
            if isinstance(value, dict):
                if MARKER in value:
                    index = value[MARKER]
                    if set(value) != {MARKER} or type(index) is not int or not 0 <= index < len(packages):
                        raise RuntimeFault("invalid_input", "Invalid private snapshot reference")
                    return packages[index]
                return {k: walk(v) for k, v in value.items()}
            if isinstance(value, list):
                return [walk(v) for v in value]
            return value

        yield walk(envelope["task"])
