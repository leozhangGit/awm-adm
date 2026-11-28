"""Durable staging reservations; no expiry releases uncertain or retained work."""

import hashlib
import re
import shutil
import time

from ..runtime.protocol import RuntimeFault, dumps, loads
from .policy import CapacityPolicy, CapacityViolation


def extend(db):
    from .maintenance import extend as maintenance_extend

    maintenance_extend(db)
    db.execute("""CREATE TABLE IF NOT EXISTS capacity_reservations (
        id TEXT PRIMARY KEY, model TEXT, purpose TEXT NOT NULL, policy BLOB NOT NULL,
        digest TEXT NOT NULL, bytes INTEGER NOT NULL CHECK(bytes>=0),
        status TEXT NOT NULL CHECK(status IN ('held','released')), created REAL NOT NULL)""")
    db.execute("CREATE INDEX IF NOT EXISTS capacity_held ON capacity_reservations(status,model)")
    db.execute("""CREATE TABLE IF NOT EXISTS capacity_allocations (
        reservation TEXT NOT NULL, path TEXT NOT NULL UNIQUE, bytes INTEGER NOT NULL CHECK(bytes>=0),
        PRIMARY KEY(reservation,path), FOREIGN KEY(reservation) REFERENCES capacity_reservations(id))""")
    db.execute("""CREATE TABLE IF NOT EXISTS gateway_capacity (
        id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL,
        requested INTEGER NOT NULL, charged INTEGER NOT NULL)""")
    db.execute("INSERT OR IGNORE INTO gateway_capacity VALUES(1,0,0,0)")


def outstanding(db, model=None):
    return db.execute(
        "SELECT coalesce(sum(max(0,r.bytes-coalesce(a.bytes,0))),0) FROM capacity_reservations r "
        "LEFT JOIN (SELECT reservation,sum(bytes) AS bytes FROM capacity_allocations GROUP BY reservation) a "
        "ON a.reservation=r.id WHERE r.status='held' AND (? IS NULL OR r.model=?)",
        (model, model),
    ).fetchone()[0]


def gateway_charge(db):
    row = db.execute("SELECT charged FROM gateway_capacity WHERE id=1").fetchone()
    return row[0] if row else 0


class Reservations:
    def __init__(self, store):
        self.store = store

    def acquire(self, identity, model, purpose, bytes_needed, policy):
        if (
            not isinstance(identity, str)
            or re.fullmatch(r"[A-Za-z0-9_-]{1,128}", identity) is None
            or not isinstance(purpose, str)
            or not 1 <= len(purpose) <= 64
            or type(bytes_needed) is not int
            or bytes_needed < 0
        ):
            raise RuntimeFault("invalid_input", "Invalid capacity reservation")
        if model is not None:
            self.store.info(model)
        captured = policy.captured()
        body = {"model": model, "purpose": purpose, "bytes": bytes_needed, "policy": captured}
        checksum = hashlib.sha256(dumps(body)).hexdigest()
        with self.store.lock, self.store.db() as db, self.store.transaction(db):
            prior = db.execute("SELECT * FROM capacity_reservations WHERE id=?", (identity,)).fetchone()
            if prior is not None:
                if prior["digest"] != checksum:
                    raise RuntimeFault(
                        "idempotency_conflict", "Reservation identity has different limits or work"
                    )
                return self._record(prior)
            # Allocated DB/WAL/staging bytes are charged once. A held reservation
            # additionally covers future writes (including their journal copies).
            held = outstanding(db)
            actual = self.store.disk_usage() + gateway_charge(db)
            self._check(
                "installation_storage_bytes",
                actual + held,
                bytes_needed,
                policy.installation_storage_bytes,
                policy,
            )
            if model is not None:
                model_held = outstanding(db, model)
                self._check(
                    "model_storage_bytes",
                    self.store.disk_usage(model) + model_held,
                    bytes_needed,
                    policy.model_storage_bytes,
                    policy,
                )
            free = shutil.disk_usage(self.store.root).free
            if held + bytes_needed + 65_536 > free:
                raise CapacityViolation(
                    "free_space_bytes",
                    "filesystem",
                    held + bytes_needed + 65_536,
                    free,
                    current=0,
                    policy_revision=policy.identity,
                    layer="filesystem_free_space",
                )
            db.execute(
                "INSERT INTO capacity_reservations VALUES(?,?,?,?,?,?,'held',?)",
                (identity, model, purpose, dumps(captured), checksum, bytes_needed, time.time()),
            )
            return self._record(
                db.execute("SELECT * FROM capacity_reservations WHERE id=?", (identity,)).fetchone()
            )

    def materialized(self, identity, path):
        """Replace reserved future bytes with an allocated owned staging file.

        Writers reserve first and fsync before this checkpoint. A crash before
        the checkpoint over-counts conservatively; replay reconciles the same
        exact path. It can never release another operation's reservation.
        """
        import stat
        from pathlib import Path

        path = Path(path).absolute()
        try:
            relative = path.relative_to(self.store.root)
        except ValueError:
            raise RuntimeFault("invalid_data_path", "Staging file is outside the owned store") from None
        if len(relative.parts) < 4 or relative.parts[0] != "staging" or relative.parts[2] != identity:
            raise RuntimeFault("invalid_data_path", "Staging file is not owned by this reservation")
        if any(
            (self.store.root / Path(*relative.parts[:i])).is_symlink()
            for i in range(1, len(relative.parts) + 1)
        ):
            raise RuntimeFault("invalid_data_path", "Staging file must not traverse a symbolic link")
        metadata = path.stat()
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1:
            raise RuntimeFault("invalid_data_path", "Staging allocation must be a private regular file")
        with self.store.lock, self.store.db() as db, self.store.transaction(db):
            row = db.execute("SELECT * FROM capacity_reservations WHERE id=?", (identity,)).fetchone()
            if row is None or row["status"] != "held":
                raise RuntimeFault("stale_context", "Reservation is not active")
            if row["model"] and row["model"] not in relative.parts:
                raise RuntimeFault("invalid_data_path", "Staging allocation belongs to another model")
            other = db.execute(
                "SELECT reservation FROM capacity_allocations WHERE path=?", (str(relative),)
            ).fetchone()
            if other and other[0] != identity:
                raise RuntimeFault("conflict", "Staging file already belongs to another reservation")
            total = db.execute(
                "SELECT coalesce(sum(bytes),0) FROM capacity_allocations WHERE reservation=? AND path!=?",
                (identity, str(relative)),
            ).fetchone()[0]
            if total + metadata.st_size > row["bytes"]:
                raise RuntimeFault("capacity_exceeded", "Staging allocation exceeds its captured reservation")
            db.execute(
                "INSERT INTO capacity_allocations VALUES(?,?,?) ON CONFLICT(reservation,path) DO UPDATE SET bytes=excluded.bytes",
                (identity, str(relative), metadata.st_size),
            )
            return metadata.st_size

    @staticmethod
    def _check(resource, current, extra, cap, policy):
        if current + extra > cap:
            raise CapacityViolation(
                resource, "storage", current + extra, cap, current=current, policy_revision=policy.identity
            )

    @staticmethod
    def _record(row):
        policy = loads(row["policy"])
        CapacityPolicy.restore(policy)
        return {
            "id": row["id"],
            "model": row["model"],
            "purpose": row["purpose"],
            "bytes": row["bytes"],
            "status": row["status"],
            "policy": policy,
        }

    def release(self, identity):
        with self.store.db() as db, self.store.transaction(db):
            if not db.execute("SELECT 1 FROM capacity_reservations WHERE id=?", (identity,)).fetchone():
                raise RuntimeFault("not_found", "Unknown capacity reservation")
            db.execute("UPDATE capacity_reservations SET status='released' WHERE id=?", (identity,))

    def held(self):
        with self.store.db() as db:
            return [
                self._record(row)
                for row in db.execute("SELECT * FROM capacity_reservations WHERE status='held' ORDER BY id")
            ]
