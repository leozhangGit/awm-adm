"""Durable local work accounting across phases, cancellation and process loss.

This journal grants no provider authority and no model publication authority.
Consumers must still fence publication against its pinned context.
"""

import hashlib
import time
from uuid import uuid4

from ..runtime.protocol import RuntimeFault, dumps, loads
from .policy import MAINTENANCE_SECONDS, MAINTENANCE_WORK

PROFILE = "adm-maintenance/1"


def capture(
    identity, model, context, policy, *, max_work=MAINTENANCE_WORK, max_ms=MAINTENANCE_SECONDS * 1000
):
    """Receiver-owned root for one operation, shared by all its local phases."""
    body = {"id": identity, "model": model, "context": context, "policy": policy.captured()}
    if max_work != MAINTENANCE_WORK:
        if type(max_work) is not int or not 1 <= max_work <= MAINTENANCE_WORK:
            raise RuntimeFault("invalid_limits", "Invalid local maintenance work reservation")
        body["max_work"] = max_work
    if max_ms != MAINTENANCE_SECONDS * 1000:
        if type(max_ms) is not int or not 1 <= max_ms <= MAINTENANCE_SECONDS * 1000:
            raise RuntimeFault("invalid_limits", "Invalid local maintenance duration reservation")
        body["max_ms"] = max_ms
    return {"profile": PROFILE, **body, "input_digest": "sha256:" + hashlib.sha256(dumps(body)).hexdigest()}


class LocalLimits(dict):
    """Private capability; an ordinary HTTP limits dictionary cannot opt into it."""

    def __init__(self, values, profile):
        super().__init__(values)
        self.maintenance = profile


def limits(runtime, owner, *, legacy=None):
    profile = owner.get("local_maintenance") if owner else None
    request = (owner or {}).get("request_limits") or runtime.config.request.model_dump()
    if profile is None:
        return dict(legacy or request)
    return LocalLimits(
        {**request, "max_work": MAINTENANCE_WORK, "max_duration_ms": MAINTENANCE_SECONDS * 1000},
        profile,
    )


def begin(store, profile):
    from .policy import CapacityPolicy

    body = {k: v for k, v in profile.items() if k not in {"profile", "input_digest"}}
    if (
        profile.get("profile") != PROFILE
        or profile.get("input_digest") != "sha256:" + hashlib.sha256(dumps(body)).hexdigest()
    ):
        raise RuntimeFault("corrupt_store", "Local maintenance authority differs from its captured input")
    manager = Maintenance(store)
    manager.create(
        profile["id"],
        profile["model"],
        "validation",
        profile["context"],
        profile["input_digest"],
        CapacityPolicy.restore(profile["policy"]),
        max_work=profile.get("max_work", MAINTENANCE_WORK),
        max_ms=profile.get("max_ms", MAINTENANCE_SECONDS * 1000),
    )
    lease = manager.claim(profile["id"], work=MAINTENANCE_WORK, milliseconds=MAINTENANCE_SECONDS * 1000)
    if lease is None:
        raise RuntimeFault(
            "resource_exhausted", "The operation's shared local validation budget is exhausted"
        )
    return manager, lease


def extend(db):
    db.execute("""CREATE TABLE IF NOT EXISTS maintenance_jobs (
        id TEXT PRIMARY KEY,model TEXT NOT NULL,identity TEXT NOT NULL,body BLOB NOT NULL,
        status TEXT NOT NULL,used_work INTEGER NOT NULL DEFAULT 0,used_ms INTEGER NOT NULL DEFAULT 0,
        checkpoint BLOB,checkpoint_digest TEXT,lease TEXT,generation TEXT,
        lease_work INTEGER NOT NULL DEFAULT 0,lease_ms INTEGER NOT NULL DEFAULT 0,updated REAL NOT NULL)""")
    db.execute("CREATE INDEX IF NOT EXISTS maintenance_queue ON maintenance_jobs(status,updated,id)")


class Maintenance:
    def __init__(self, store, *, now=time.time):
        self.store, self.now = store, now
        with store.db() as db:
            extend(db)
            # A previous process can no longer report how much of its reserved
            # slice ran. Consume that slice; a restart is never a budget refill.
            db.execute(
                """UPDATE maintenance_jobs SET
                used_work=used_work+lease_work,used_ms=used_ms+lease_ms,
                status='queued',lease=NULL,lease_work=0,lease_ms=0,generation=NULL
                WHERE status='running' AND generation != ?""",
                (store.generation,),
            )

    def create(
        self,
        identity,
        model,
        kind,
        context,
        input_digest,
        policy,
        *,
        max_work=MAINTENANCE_WORK,
        max_ms=MAINTENANCE_SECONDS * 1000,
    ):
        if not isinstance(identity, str) or not 1 <= len(identity) <= 128:
            raise RuntimeFault("invalid_input", "Invalid maintenance identity")
        if kind not in {"validation", "index", "import", "export", "migration"}:
            raise RuntimeFault("invalid_input", "Unsupported local maintenance operation")
        if (
            type(max_work) is not int
            or not 1 <= max_work <= MAINTENANCE_WORK
            or type(max_ms) is not int
            or not 1 <= max_ms <= MAINTENANCE_SECONDS * 1000
        ):
            raise RuntimeFault("invalid_limits", "Local maintenance bounds exceed supported envelope")
        from ..engine.candidates import hash_id

        hash_id(input_digest)
        self.store.info(model)
        body = {
            "profile": PROFILE,
            "model": model,
            "kind": kind,
            "context": context,
            "input_digest": input_digest,
            "policy": policy.captured(),
            "max_work": max_work,
            "max_ms": max_ms,
        }
        checksum = hashlib.sha256(dumps(body)).hexdigest()
        with self.store.db() as db, self.store.transaction(db):
            old = db.execute("SELECT * FROM maintenance_jobs WHERE id=?", (identity,)).fetchone()
            if old is not None:
                if old["identity"] != checksum:
                    raise RuntimeFault("conflict", "Maintenance identity has different pinned input")
                return self._record(old)
            db.execute(
                "INSERT INTO maintenance_jobs(id,model,identity,body,status,updated) VALUES(?,?,?,?,?,?)",
                (identity, model, checksum, dumps(body), "queued", self.now()),
            )
            return self._record(
                db.execute("SELECT * FROM maintenance_jobs WHERE id=?", (identity,)).fetchone()
            )

    def get(self, identity):
        with self.store.db() as db:
            return self._record(self._row(db, identity))

    def claim(self, identity, *, work=1_000_000, milliseconds=30_000):
        if type(work) is not int or work < 1 or type(milliseconds) is not int or milliseconds < 1:
            raise RuntimeFault("invalid_limits", "Local work slices must be positive")
        with self.store.db() as db, self.store.transaction(db):
            row = self._row(db, identity)
            body = loads(row["body"])
            self.store.info(row["model"])
            if row["status"] != "queued":
                raise RuntimeFault("stale_context", "Maintenance job is not queued")
            left_work = body["max_work"] - row["used_work"]
            left_ms = body["max_ms"] - row["used_ms"]
            if left_work <= 0 or left_ms <= 0:
                db.execute("UPDATE maintenance_jobs SET status='inconclusive' WHERE id=?", (identity,))
                return None
            lease = str(uuid4())
            db.execute(
                """UPDATE maintenance_jobs SET status='running',lease=?,generation=?,
                       lease_work=?,lease_ms=?,updated=? WHERE id=?""",
                (
                    lease,
                    self.store.generation,
                    min(work, left_work),
                    min(milliseconds, left_ms),
                    self.now(),
                    identity,
                ),
            )
            return self._record(self._row(db, identity))

    def finish(self, identity, lease, *, work, milliseconds, checkpoint=None, completed=False):
        raw = dumps(checkpoint) if checkpoint is not None else None
        if raw is not None and len(raw) > 262144:
            raise RuntimeFault("resource_exhausted", "Checkpoint metadata exceeds its bound")
        with self.store.db() as db, self.store.transaction(db):
            row = self._row(db, identity)
            if (
                row["status"] != "running"
                or row["lease"] != lease
                or row["generation"] != self.store.generation
            ):
                raise RuntimeFault("stale_context", "Maintenance lease cannot finish this job")
            self.store.info(row["model"])
            if (
                type(work) is not int
                or not 0 <= work <= row["lease_work"]
                or type(milliseconds) is not int
                or not 0 <= milliseconds <= row["lease_ms"]
            ):
                raise RuntimeFault("invalid_input", "Reported local work exceeds its captured slice")
            db.execute(
                """UPDATE maintenance_jobs SET used_work=used_work+?,used_ms=used_ms+?,
                       checkpoint=?,checkpoint_digest=?,status=?,lease=NULL,lease_work=0,lease_ms=0,
                       generation=NULL,updated=? WHERE id=?""",
                (
                    work,
                    milliseconds,
                    raw,
                    hashlib.sha256(raw).hexdigest() if raw else None,
                    "completed" if completed else "queued",
                    self.now(),
                    identity,
                ),
            )
            return self._record(self._row(db, identity))

    def cancel(self, identity):
        with self.store.db() as db, self.store.transaction(db):
            row = self._row(db, identity)
            if row["status"] in {"completed", "inconclusive", "cancelled"}:
                return self._record(row)
            db.execute(
                """UPDATE maintenance_jobs SET status='cancelled',used_work=used_work+lease_work,
                       used_ms=used_ms+lease_ms,lease=NULL,lease_work=0,lease_ms=0 WHERE id=?""",
                (identity,),
            )
            return self._record(self._row(db, identity))

    def complete(self, identity):
        """Close a finished multi-phase owner without granting another slice."""
        with self.store.db() as db, self.store.transaction(db):
            row = self._row(db, identity)
            if row["status"] == "queued":
                db.execute(
                    "UPDATE maintenance_jobs SET status='completed',updated=? WHERE id=?",
                    (self.now(), identity),
                )
            elif row["status"] == "running":
                raise RuntimeFault("busy", "Local validation is still running")
            return self._record(self._row(db, identity))

    @staticmethod
    def _row(db, identity):
        row = db.execute("SELECT * FROM maintenance_jobs WHERE id=?", (identity,)).fetchone()
        if row is None:
            raise RuntimeFault("not_found", "Unknown maintenance job")
        return row

    @staticmethod
    def _record(row):
        body = loads(row["body"])
        if hashlib.sha256(dumps(body)).hexdigest() != row["identity"]:
            raise RuntimeFault("corrupt_store", "Maintenance input identity differs")
        checkpoint = row["checkpoint"]
        if checkpoint is not None and (
            not isinstance(checkpoint, bytes)
            or hashlib.sha256(checkpoint).hexdigest() != row["checkpoint_digest"]
        ):
            raise RuntimeFault("corrupt_store", "Maintenance checkpoint digest differs")
        return {
            "id": row["id"],
            **body,
            "status": row["status"],
            "used_work": row["used_work"],
            "used_ms": row["used_ms"],
            "checkpoint": loads(checkpoint) if checkpoint else None,
            "lease": row["lease"],
            "lease_work": row["lease_work"],
            "lease_ms": row["lease_ms"],
        }
