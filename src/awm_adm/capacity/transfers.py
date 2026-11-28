"""Durable bounded snapshot byte transfers, independent of provider authority."""

import hashlib
import os
import shutil
import sqlite3
import threading
import time
from uuid import uuid4

from pydantic import Field, model_validator

from ..contracts import ClosedModel, Identifier
from ..engine.errors import ADMError
from ..runtime.handles import ArchiveHandle
from ..runtime.output import StagedSnapshot
from ..runtime.protocol import RuntimeFault, dumps, loads, unpack
from ..runtime.supervisor import Supervisor
from .maintenance import capture, limits
from .policy import CapacityPolicy
from .reservations import Reservations

CHUNK = 1_048_576
FINAL = {"completed", "failed", "cancelled", "interrupted"}


class TransferInput(ClosedModel):
    idempotency_key: Identifier
    kind: str = Field(pattern="^(import|export)$")
    adm_id: str | None = None
    revision_id: str | None = None
    name: str | None = Field(default=None, min_length=1, max_length=128)
    mode: str = Field(default="backward", pattern="^(forward|backward)$")
    bytes: int | None = Field(default=None, ge=1, le=2_415_919_104, strict=True)
    digest: str | None = Field(default=None, pattern="^sha256:[0-9a-f]{64}$")

    @model_validator(mode="after")
    def shape(self):
        if self.kind == "export":
            if not self.adm_id or not self.revision_id or self.name or self.bytes or self.digest:
                raise ValueError("Export needs an exact model/revision and no import fields")
        elif not self.name or not self.bytes or self.adm_id or self.revision_id:
            raise ValueError("Import needs a name and byte count; an expected archive digest is optional")
        return self


class Transfers:
    def __init__(self, runtime, *, start=True):
        self.rt, self.store = runtime, runtime.store
        self.stop, self.wake = threading.Event(), threading.Event()
        self.lock = threading.Lock()
        self.supervisor = Supervisor(1, store=self.store)
        self.thread = None
        self.active = None
        with self.store.db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS snapshot_transfers (
                id TEXT PRIMARY KEY,idem TEXT NOT NULL UNIQUE,identity TEXT NOT NULL,
                status TEXT NOT NULL,body BLOB NOT NULL,created REAL NOT NULL)""")
            db.execute(
                "CREATE INDEX IF NOT EXISTS snapshot_transfer_queue ON snapshot_transfers(status,created)"
            )
            db.execute("""CREATE TABLE IF NOT EXISTS snapshot_chunks (
                transfer TEXT NOT NULL,offset INTEGER NOT NULL,bytes INTEGER NOT NULL,digest TEXT NOT NULL,
                PRIMARY KEY(transfer,offset))""")
            for row in db.execute("SELECT body FROM snapshot_transfers WHERE status='running'").fetchall():
                item = loads(row[0])
                destination = None
                if item.get("destination"):
                    try:
                        destination = self.store.info(item["destination"])
                    except RuntimeFault as error:
                        if error.code not in {"not_found", "gone"}:
                            raise
                if destination and destination["status"] == "ready":
                    item.update(status="completed", result=destination)
                else:
                    item.update(status="interrupted", error="app_restarted")
                self._save(db, item)
                Reservations(self.store).release(item["id"])
            # Upload progress is journaled only after fsync. Discard an uncommitted
            # tail; committed chunks remain byte-for-byte retryable.
            for row in db.execute("SELECT body FROM snapshot_transfers WHERE status='uploading'"):
                item = loads(row[0])
                path = self.path(item)
                if not path.exists() or path.stat().st_size < item["received_bytes"]:
                    raise RuntimeFault("corrupt_store", "Snapshot upload lost committed bytes")
                with path.open("r+b") as stream:
                    stream.truncate(item["received_bytes"])
            reservations = Reservations(self.store)
            for held in reservations.held():
                if held["purpose"] != "snapshot_transfer":
                    continue
                row = db.execute("SELECT status FROM snapshot_transfers WHERE id=?", (held["id"],)).fetchone()
                if row is None:
                    root = self.store.root / "staging" / (held["model"] or "installation") / held["id"]
                    if any(p.is_symlink() for p in (root, root.parent, root.parent.parent)):
                        raise RuntimeFault("invalid_data_path", "Unregistered transfer path is linked")
                    if root.exists():
                        shutil.rmtree(root)
                if row is None or row[0] in FINAL:
                    reservations.release(held["id"])
        if start:
            self.thread = threading.Thread(target=self.loop, name="adm-transfers", daemon=True)
            self.thread.start()

    def path(self, item):
        owner = item["input"].get("adm_id") or "installation"
        path = self.store.root / "staging" / owner / item["id"] / "snapshot.adm"
        if any(p.is_symlink() for p in (path, path.parent, path.parent.parent, path.parent.parent.parent)):
            raise RuntimeFault("invalid_data_path", "Snapshot transfer path is linked")
        return path

    def _get(self, db, identity):
        row = db.execute("SELECT body FROM snapshot_transfers WHERE id=?", (identity,)).fetchone()
        if row is None:
            raise RuntimeFault("not_found", "Unknown snapshot transfer")
        return loads(row[0])

    @staticmethod
    def _save(db, item):
        db.execute(
            "UPDATE snapshot_transfers SET status=?,body=? WHERE id=?",
            (item["status"], dumps(item), item["id"]),
        )

    def view(self, item):
        for model in (item["input"].get("adm_id"), item.get("destination")):
            if model:
                try:
                    self.store.info(model)
                except RuntimeFault as error:
                    if error.code not in {"gone", "not_found"}:
                        raise
                    item = {
                        **item,
                        "result": None,
                        "diagnostic": None,
                        "status": "cancelled",
                        "error": "gone",
                        "retained": False,
                    }
                    break
        return {
            k: item.get(k)
            for k in (
                "id",
                "kind",
                "status",
                "received_bytes",
                "bytes",
                "digest",
                "result",
                "error",
                "diagnostic",
            )
        } | {"chunk_bytes": CHUNK, "profile": "adm-snapshot-stream/1", "retained": item.get("retained", True)}

    def get(self, identity):
        with self.store.db() as db:
            return self.view(self._get(db, identity))

    def list(self, page=0, limit=20):
        if type(page) is not int or page < 0 or type(limit) is not int or not 1 <= limit <= 100:
            raise RuntimeFault("invalid_input", "Invalid transfer page bounds")
        with self.store.db() as db:
            rows = db.execute(
                "SELECT body FROM snapshot_transfers ORDER BY created DESC,id DESC LIMIT ? OFFSET ?",
                (limit, page * limit),
            ).fetchall()
            total = db.execute("SELECT count(*) FROM snapshot_transfers").fetchone()[0]
        return {
            "items": [self.view(loads(row[0])) for row in rows],
            "total": total,
            "page": page,
            "limit": limit,
        }

    def create(self, source):
        body = TransferInput.model_validate(source).model_dump()
        identity = hashlib.sha256(dumps(body)).hexdigest()
        with self.store.lock, self.store.db() as db:
            old = db.execute(
                "SELECT identity,body FROM snapshot_transfers WHERE idem=?", (body["idempotency_key"],)
            ).fetchone()
            if old:
                if old[0] != identity:
                    raise RuntimeFault("conflict", "Snapshot transfer identity has different input")
                return self.view(loads(old[1]))
            if (
                db.execute(
                    "SELECT count(*) FROM snapshot_transfers WHERE status IN ('uploading','queued','running')"
                ).fetchone()[0]
                >= 4
            ):
                raise RuntimeFault("busy", "Snapshot transfer queue is full")
            policy = self.rt.settings.values.capacity
            policy.require_supported()
            context = (
                self.store.revision(body["adm_id"], body["revision_id"], include_snapshot=False)["context"]
                if body["kind"] == "export"
                else None
            )
            amount = body["bytes"] or policy.snapshot_archive_bytes
            if amount > policy.snapshot_archive_bytes:
                raise RuntimeFault("capacity_exceeded", "Archive exceeds captured transfer capacity")
            uid = "transfer-" + str(uuid4())
            item = {
                "id": uid,
                "kind": body["kind"],
                "input": body,
                "policy": policy.captured(),
                "context": context,
                "status": "uploading" if body["kind"] == "import" else "queued",
                "received_bytes": 0,
                "bytes": body["bytes"],
                "digest": body["digest"],
                "result": None,
                "error": None,
            }
            reservations = Reservations(self.store)
            reservations.acquire(uid, body["adm_id"], "snapshot_transfer", amount + 65536, policy)
            path = self.path(item)
            try:
                path.parent.mkdir(parents=True, mode=0o700, exist_ok=False)
                if item["status"] == "uploading":
                    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
                    os.close(fd)
                db.execute(
                    "INSERT INTO snapshot_transfers VALUES(?,?,?,?,?,?)",
                    (uid, body["idempotency_key"], identity, item["status"], dumps(item), time.time()),
                )
            except BaseException:
                if path.parent.exists():
                    shutil.rmtree(path.parent)
                reservations.release(uid)
                raise
        self.wake.set()
        return self.view(item)

    def append(self, identity, offset, content):
        if type(offset) is not int or offset < 0 or not 0 < len(content) <= CHUNK:
            raise RuntimeFault("invalid_input", "Upload chunks need an offset and at most 1 MiB")
        checksum = hashlib.sha256(content).hexdigest()
        with self.store.lock, self.store.db() as db, self.store.transaction(db):
            item = self._get(db, identity)
            prior = db.execute(
                "SELECT bytes,digest FROM snapshot_chunks WHERE transfer=? AND offset=?", (identity, offset)
            ).fetchone()
            if prior:
                if tuple(prior) != (len(content), checksum):
                    raise RuntimeFault("conflict", "Upload chunk differs from its retained identity")
                return self.view(item)
            if (
                item["status"] != "uploading"
                or offset != item["received_bytes"]
                or offset + len(content) > item["bytes"]
            ):
                raise RuntimeFault("conflict", "Upload offset or transfer state changed")
            path = self.path(item)
            with path.open("r+b") as output:
                output.seek(offset)
                output.write(content)
                output.truncate()
                output.flush()
                os.fsync(output.fileno())
            item["received_bytes"] += len(content)
            db.execute(
                "INSERT INTO snapshot_chunks VALUES(?,?,?,?)", (identity, offset, len(content), checksum)
            )
            self._save(db, item)
        Reservations(self.store).materialized(identity, path)
        return self.view(item)

    def complete(self, identity):
        with self.store.lock, self.store.db() as db, self.store.transaction(db):
            item = self._get(db, identity)
            if item["status"] != "uploading":
                return self.view(item)
            if item["received_bytes"] != item["bytes"]:
                raise RuntimeFault("conflict", "Upload is incomplete")
            item["status"] = "queued"
            self.path(item).chmod(0o400)
            self._save(db, item)
        self.wake.set()
        return self.view(item)

    def cancel(self, identity):
        with self.store.lock, self.store.db() as db, self.store.transaction(db):
            item = self._get(db, identity)
            if self.active and self.active[0] == identity:
                self.active[1].set()
            if item["status"] not in FINAL:
                item["status"] = "cancelled"
            item["retained"] = False
            self._save(db, item)
            path = self.path(item)
            if path.parent.exists():
                shutil.rmtree(path.parent)
        Reservations(self.store).release(identity)
        return self.view(item)

    def fence_model(self, model, db):
        """Erase owned transfer content after model deletion fences authority."""
        with self.store.lock:
            rows = db.execute(
                "SELECT body FROM snapshot_transfers WHERE "
                "json_extract(body,'$.input.adm_id')=? OR json_extract(body,'$.destination')=?",
                (model, model),
            ).fetchall()
            for row in rows:
                item = loads(row[0])
                if self.active and self.active[0] == item["id"]:
                    self.active[1].set()
                path = self.path(item)
                if path.parent.exists():
                    shutil.rmtree(path.parent)
                db.execute("UPDATE capacity_reservations SET status='released' WHERE id=?", (item["id"],))
                item.update(
                    status="cancelled",
                    retained=False,
                    result=None,
                    error="gone",
                    context={},
                    input={"adm_id": item["input"]["adm_id"]},
                )
                self._save(db, item)

    def download(self, identity, offset=0):
        with self.store.lock, self.store.db() as db:
            item = self._get(db, identity)
            if item["kind"] != "export" or item["status"] != "completed":
                raise RuntimeFault("conflict", "Export is not ready")
            if item.get("retained") is False:
                raise RuntimeFault("gone", "Export bytes were released")
            self.store.info(item["input"]["adm_id"])
            if type(offset) is not int or not 0 <= offset <= item["bytes"]:
                raise RuntimeFault("invalid_input", "Invalid download offset")
            with self.path(item).open("rb") as source:
                source.seek(offset)
                content = source.read(CHUNK)
            return content, item["bytes"], item["digest"]

    def tick(self):
        if not self.lock.acquire(blocking=False):
            return False
        item = value = None
        phase = "claim"
        try:
            with self.store.lock, self.store.db() as db:
                row = db.execute(
                    "SELECT body FROM snapshot_transfers WHERE status='queued' ORDER BY created LIMIT 1"
                ).fetchone()
                if row is None:
                    return False
                item = loads(row[0])
                item["status"] = "running"
                if item["kind"] == "import":
                    item["destination"] = self.store.reserve(item["input"]["name"])
                self._save(db, item)
                cancelled = threading.Event()
                self.active = (item["id"], cancelled)
            model = item.get("destination") or item["input"]["adm_id"]
            policy = CapacityPolicy.restore(item["policy"])
            profile = capture(item["id"], model, item["context"], policy)
            caps = limits(self.rt, {"local_maintenance": profile})
            phase = "input_digest"
            path = self.path(item)
            if item["kind"] == "import":
                from ..engine.budget import Budget
                from .maintenance import begin

                manager, lease = begin(self.store, profile)
                started = time.monotonic()
                budget = Budget(lease["lease_work"], lease["lease_ms"] / 1000)
                try:
                    hasher = hashlib.sha256()
                    with path.open("rb") as source:
                        while chunk := source.read(CHUNK):
                            if cancelled.is_set() or self.stop.is_set():
                                raise RuntimeFault("cancelled", "Snapshot import was cancelled")
                            budget.tick()
                            hasher.update(chunk)
                    checksum = "sha256:" + hasher.hexdigest()
                finally:
                    manager.finish(
                        lease["id"],
                        lease["lease"],
                        work=min(budget.used, lease["lease_work"]),
                        milliseconds=min(lease["lease_ms"], max(1, int((time.monotonic() - started) * 1000))),
                        checkpoint={"phase": "import_digest"},
                    )
                if item["digest"] is not None and checksum != item["digest"]:
                    raise RuntimeFault("invalid_input", "Snapshot archive digest differs")
                item["digest"] = checksum
                task = {
                    "operation": "prepare",
                    "snapshot": ArchiveHandle.create(path),
                    "mode": item["input"]["mode"],
                    "limits": caps,
                }
            else:
                pinned = self.store.revision(model, item["input"]["revision_id"], handle=True)
                task = {
                    "operation": "export",
                    "snapshot": pinned["snapshot"],
                    "context": pinned["context"],
                    "limits": caps,
                }
            # Scope is the model for deletion fencing; transfer cancellation has
            # its own event and durable publication fence below.
            phase = "checked_compute_and_staging"
            value = self.supervisor.run(task, cancel=cancelled, scope=model)
            if item["kind"] == "export":
                phase = "export_bytes"
                from .maintenance import begin

                manager, lease = begin(self.store, profile)
                started, count, completed = time.monotonic(), lease["lease_work"], False
                try:
                    from ..engine.budget import Budget
                    from ..engine.streams import write
                    from ..runtime.protocol import temporal_features

                    budget = Budget(lease["lease_work"], lease["lease_ms"] / 1000)
                    package = unpack(value["snapshot"])
                    if isinstance(package, StagedSnapshot):
                        os.rename(package.files.path, path)
                        budget.tick()
                    else:
                        with path.open("xb") as output:
                            write(
                                package,
                                output,
                                features=temporal_features(package),
                                budget=budget,
                                payload_limit=policy.snapshot_payload_bytes,
                                archive_limit=policy.snapshot_archive_bytes,
                            )
                            output.flush()
                            os.fsync(output.fileno())
                    with path.open("rb") as source:
                        hasher = hashlib.sha256()
                        while chunk := source.read(CHUNK):
                            if cancelled.is_set() or self.stop.is_set():
                                raise RuntimeFault("cancelled", "Snapshot export was cancelled")
                            budget.tick()
                            hasher.update(chunk)
                    item["digest"] = "sha256:" + hasher.hexdigest()
                    item["bytes"] = item["received_bytes"] = path.stat().st_size
                    Reservations(self.store).materialized(item["id"], path)
                    path.chmod(0o400)
                    count = budget.used
                    completed = True
                finally:
                    manager.finish(
                        lease["id"],
                        lease["lease"],
                        work=count,
                        milliseconds=min(lease["lease_ms"], max(1, int((time.monotonic() - started) * 1000))),
                        checkpoint={"phase": "export_bytes"},
                        completed=completed,
                    )
            phase = "publication"
            with self.store.lock, self.store.db() as db:
                if self._get(db, item["id"])["status"] != "running" or self.stop.is_set():
                    raise RuntimeFault("cancelled", "Transfer no longer authorizes publication")
                if item["kind"] == "import":
                    item["result"] = self.store.install(model, value, item["input"]["mode"])
                item["status"] = "completed"
                self._save(db, item)
            from .maintenance import Maintenance

            Maintenance(self.store).complete(profile["id"])
            Reservations(self.store).release(item["id"])
            return True
        except (RuntimeFault, ADMError, ValueError, OSError, sqlite3.Error) as error:
            if item:
                with self.store.db() as db:
                    if self._get(db, item["id"])["status"] == "running":
                        item.update(
                            status="failed",
                            error=error.code
                            if isinstance(error, (RuntimeFault, ADMError))
                            else "invalid_snapshot",
                            diagnostic={
                                "stage": phase,
                                "exception_type": type(error).__name__,
                                "errno": getattr(error, "errno", None),
                                "sqlite_errorname": getattr(error, "sqlite_errorname", None),
                                "local": getattr(error, "local_diagnostic", None),
                            },
                        )
                        self._save(db, item)
                if item.get("destination"):
                    self.store.failed_creation(item["destination"])
                Reservations(self.store).release(item["id"])
            return True
        finally:
            if value and isinstance(value.get("snapshot"), StagedSnapshot):
                value["snapshot"].close()
            self.active = None
            self.lock.release()

    def loop(self):
        while not self.stop.is_set():
            if not self.tick():
                self.wake.wait(0.25)
                self.wake.clear()

    def close(self):
        self.stop.set()
        if self.active:
            self.active[1].set()
        self.wake.set()
        self.supervisor.close()
        if self.thread:
            self.thread.join(timeout=5)
