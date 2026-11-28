"""Private indexed project journal, with exact restartable legacy conversion."""

import fcntl
import hashlib
import json
import os
import shutil
import sqlite3
from collections.abc import MutableMapping
from contextlib import contextmanager
from pathlib import Path

from .client import Problem

APP_ID = 0x41444D50
MAX_RECORD = 16_777_216
DEFAULT_STORAGE = 1_073_741_824


def encode(value):
    raw = json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True).encode()
    if len(raw) > MAX_RECORD:
        raise Problem(
            "state_full", "One journal record exceeds its byte allowance; retain its receipt separately."
        )
    return raw


def checked(raw, digest):
    if hashlib.sha256(raw).hexdigest() != digest:
        raise Problem(
            "invalid_state", "The private journal failed its integrity check; preserve it for recovery."
        )
    return json.loads(raw)


class Records(MutableMapping):
    """Only touched records are read/saved; nested edits remain visible until save."""

    def __init__(self, db, collection):
        self.db, self.collection = db, collection
        self.cache, self.deleted = {}, set()

    def __getitem__(self, key):
        if key in self.deleted:
            raise KeyError(key)
        if key not in self.cache:
            row = self.db.execute(
                "SELECT body,digest FROM records WHERE collection=? AND id=?", (self.collection, key)
            ).fetchone()
            if row is None:
                raise KeyError(key)
            self.cache[key] = checked(*row)
        return self.cache[key]

    def __setitem__(self, key, value):
        if not isinstance(key, str) or not 1 <= len(key) <= 128 or not isinstance(value, dict):
            raise Problem("invalid_state", "Invalid journal record.")
        self.deleted.discard(key)
        self.cache[key] = value

    def __delitem__(self, key):
        if key not in self:
            raise KeyError(key)
        self.cache.pop(key, None)
        self.deleted.add(key)

    def __iter__(self):
        seen = set()
        for (key,) in self.db.execute(
            "SELECT id FROM records WHERE collection=? ORDER BY seq", (self.collection,)
        ):
            seen.add(key)
            if key not in self.deleted:
                yield key
        yield from (key for key in self.cache if key not in seen and key not in self.deleted)

    def __len__(self):
        return (
            self.db.execute("SELECT count(*) FROM records WHERE collection=?", (self.collection,)).fetchone()[
                0
            ]
            + sum(
                not self.db.execute(
                    "SELECT 1 FROM records WHERE collection=? AND id=?", (self.collection, k)
                ).fetchone()
                for k in self.cache
            )
            - sum(
                bool(
                    self.db.execute(
                        "SELECT 1 FROM records WHERE collection=? AND id=?", (self.collection, k)
                    ).fetchone()
                )
                for k in self.deleted
            )
        )

    def page(self, after=0, limit=20):
        if type(after) is not int or after < 0 or type(limit) is not int or not 1 <= limit <= 100:
            raise Problem("invalid_read", "Use a nonnegative history cursor and a bounded page.")
        rows = self.db.execute(
            "SELECT seq,id FROM records WHERE collection=? AND (?=0 OR seq<?) ORDER BY seq DESC LIMIT ?",
            (self.collection, after, after, limit + 1),
        ).fetchall()
        return {
            "items": [(key, self[key]) for _, key in rows[:limit]],
            "next_cursor": rows[limit - 1][0] if len(rows) > limit else None,
            "complete": len(rows) <= limit,
            "total": len(self),
        }

    def flush(self):
        for key in self.deleted:
            self.db.execute("DELETE FROM records WHERE collection=? AND id=?", (self.collection, key))
        for key, value in self.cache.items():
            raw = encode(value)
            checksum = hashlib.sha256(raw).hexdigest()
            self.db.execute(
                "INSERT INTO records(collection,id,body,digest) VALUES(?,?,?,?) ON CONFLICT(collection,id) DO UPDATE SET body=excluded.body,digest=excluded.digest WHERE digest!=excluded.digest",
                (self.collection, key, raw, checksum),
            )
        self.deleted.clear()


def history(records, after=0, limit=20):
    if isinstance(records, Records):
        return records.page(after, limit)
    # Small in-memory callers remain supported.
    rows = list(records.items())
    stop = len(rows) if after == 0 else min(after, len(rows))
    return {
        "items": list(reversed(rows[max(0, stop - limit) : stop])),
        "total": len(rows),
        "complete": stop <= limit,
        "next_cursor": stop - limit if stop > limit else None,
    }


class Journal:
    def __init__(self, root, *, storage_bytes=DEFAULT_STORAGE):
        self.root = Path(root)
        if type(storage_bytes) is not int or storage_bytes < 1_048_576:
            raise ValueError("Journal storage must allow at least 1 MiB")
        self.storage_bytes = storage_bytes

    @staticmethod
    def identity(project):
        path = Path(project).resolve(strict=True)
        stat = path.stat()
        identity = [str(path), stat.st_dev, stat.st_ino, getattr(stat, "st_birthtime", None)]
        return identity, hashlib.sha256(json.dumps(identity).encode()).hexdigest()

    def _space(self, path, extra):
        size = sum(p.stat().st_size for p in self.root.glob(path.name + "*") if p.is_file())
        if (
            size + 2 * extra + 65536 > self.storage_bytes
            or shutil.disk_usage(self.root).free < 2 * extra + 65536
        ):
            raise Problem(
                "state_full",
                "Private journal storage is full; existing work and recovery identities are preserved.",
            )

    @contextmanager
    def project(self, project):
        identity, key = self.identity(project)
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self.root.is_symlink():
            raise Problem("unsafe_state", "Plugin state must be in a private directory, not a symbolic link.")
        self.root.chmod(0o700)
        fd = os.open(self.root / (key + ".lock"), os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        db = None
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            target, legacy = self.root / (key + ".db"), self.root / (key + ".json")
            if any(
                (self.root / (key + suffix)).is_symlink()
                for suffix in (".db", ".db-wal", ".db-shm", ".json", ".json.legacy")
            ):
                raise Problem("unsafe_state", "Refusing a linked journal file.")
            db = sqlite3.connect(target, isolation_level=None, timeout=2)
            target.chmod(0o600)
            app_id, version = (
                db.execute("PRAGMA application_id").fetchone()[0],
                db.execute("PRAGMA user_version").fetchone()[0],
            )
            occupied = db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
            if (occupied and app_id != APP_ID) or version not in (0, 1):
                raise Problem("invalid_state", "The project journal format is not supported.")
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA synchronous=FULL")
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute(f"PRAGMA max_page_count={self.storage_bytes // 4096}")
            if version == 0:
                source = None
                if legacy.exists():
                    if legacy.stat().st_size > 8_388_608:
                        raise Problem(
                            "invalid_state",
                            "Legacy journal exceeds its original format bound; preserve it for recovery.",
                        )
                    source = legacy.read_bytes()
                    state = json.loads(source)
                else:
                    state = {
                        "profile": "awm-adm-project/1",
                        "identity": identity,
                        "binding": None,
                        "creation": None,
                        "work": {},
                    }
                if (
                    not isinstance(state, dict)
                    or state.get("profile") != "awm-adm-project/1"
                    or state.get("identity") != identity
                    or not isinstance(state.get("work"), dict)
                    or not {"binding", "creation"}.issubset(state)
                ):
                    raise Problem("invalid_state", "The saved project binding does not match this project.")
                self._space(target, len(encode(state)))
                db.execute("BEGIN IMMEDIATE")
                try:
                    db.execute(
                        "CREATE TABLE metadata(id INTEGER PRIMARY KEY CHECK(id=1),body BLOB NOT NULL,digest TEXT NOT NULL,legacy_digest TEXT)"
                    )
                    db.execute(
                        "CREATE TABLE records(seq INTEGER PRIMARY KEY AUTOINCREMENT,collection TEXT NOT NULL,id TEXT NOT NULL,body BLOB NOT NULL,digest TEXT NOT NULL,UNIQUE(collection,id))"
                    )
                    db.execute("CREATE INDEX journal_page ON records(collection,seq)")
                    meta = {k: v for k, v in state.items() if k not in ("work", "mode_operations")}
                    raw = encode(meta)
                    db.execute(
                        "INSERT INTO metadata VALUES(1,?,?,?)",
                        (
                            raw,
                            hashlib.sha256(raw).hexdigest(),
                            hashlib.sha256(source).hexdigest() if source is not None else None,
                        ),
                    )
                    for collection in ("work", "mode_operations"):
                        values = state.get(collection, {})
                        if not isinstance(values, dict):
                            raise Problem("invalid_state", "Invalid legacy operation journal.")
                        records = Records(db, collection)
                        for k, v in values.items():
                            records[k] = v
                        records.flush()
                        # Exact semantic verification precedes transactional cutover.
                        if {k: v for k, v in Records(db, collection).items()} != values:
                            raise Problem(
                                "invalid_state", "Journal conversion failed its preservation check."
                            )
                    db.execute(f"PRAGMA application_id={APP_ID}")
                    db.execute("PRAGMA user_version=1")
                    db.commit()
                except BaseException:
                    db.rollback()
                    raise
            row = db.execute("SELECT body,digest,legacy_digest FROM metadata WHERE id=1").fetchone()
            if row is None:
                raise Problem("invalid_state", "Project journal metadata is missing.")
            state = checked(row[0], row[1])
            if state.get("identity") != identity or state.get("profile") != "awm-adm-project/1":
                raise Problem("invalid_state", "The saved project binding does not match this project.")
            if legacy.exists():
                if row[2] is None or hashlib.sha256(legacy.read_bytes()).hexdigest() != row[2]:
                    raise Problem(
                        "invalid_state",
                        "Legacy journal changed after conversion; preserve both files for recovery.",
                    )
                archived = self.root / (key + ".json.legacy")
                if archived.exists() and archived.read_bytes() != legacy.read_bytes():
                    raise Problem(
                        "invalid_state", "Legacy journal archive differs; neither file was replaced."
                    )
                os.replace(legacy, archived)
            for collection in ("work", "mode_operations"):
                state[collection] = Records(db, collection)

            def save():
                raw = encode({k: v for k, v in state.items() if k not in ("work", "mode_operations")})
                extra = len(raw) + sum(
                    len(encode(v)) for c in ("work", "mode_operations") for v in state[c].cache.values()
                )
                self._space(target, extra)
                db.execute("BEGIN IMMEDIATE")
                try:
                    for collection in ("work", "mode_operations"):
                        state[collection].flush()
                    db.execute(
                        "UPDATE metadata SET body=?,digest=? WHERE id=1",
                        (raw, hashlib.sha256(raw).hexdigest()),
                    )
                    db.commit()
                except BaseException:
                    db.rollback()
                    raise

            yield state, save
        except (json.JSONDecodeError, UnicodeError, sqlite3.DatabaseError):
            raise Problem(
                "invalid_state", "The project journal is unreadable; preserve it before recovery."
            ) from None
        finally:
            if db is not None:
                db.close()
            os.close(fd)
