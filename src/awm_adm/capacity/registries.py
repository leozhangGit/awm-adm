"""Immutable aggregate registries with exact leaf identities and bounded pages.

Registries are interpretation/ownership metadata, not accepted algebraic proofs.
Indexing a document never grants authority to install it.
"""

import base64
import hashlib
import json

from ..engine.artifacts import digest
from ..engine.structural import MAX_STRUCTURE_BYTES
from ..runtime.protocol import RuntimeFault, dumps, loads
from .policy import REGISTRY_ENTRIES

PROFILE = "adm-registry-reference/1"
COLLECTIONS = {
    "sources": (
        ("projection", "entities"),
        ("projection", "predicates"),
        ("projection", "cells"),
        ("sources",),
    ),
    "language": (("aliases",), ("parameter_units",), ("parameter_roles",), ("value_aliases",)),
}


def extend(db):
    db.execute(
        "CREATE TABLE IF NOT EXISTS registry_documents (digest TEXT PRIMARY KEY,kind TEXT NOT NULL,header BLOB NOT NULL,header_digest TEXT NOT NULL,bytes INTEGER NOT NULL)"
    )
    db.execute("CREATE TABLE IF NOT EXISTS registry_values (digest TEXT PRIMARY KEY,body BLOB NOT NULL)")
    db.execute(
        "CREATE TABLE IF NOT EXISTS registry_members (document TEXT NOT NULL,collection TEXT NOT NULL,position INTEGER NOT NULL,name TEXT NOT NULL,digest TEXT NOT NULL,PRIMARY KEY(document,collection,position),UNIQUE(document,collection,name))"
    )
    db.execute(
        "CREATE INDEX IF NOT EXISTS registry_member_lookup ON registry_members(document,collection,name)"
    )
    db.execute(
        "CREATE TABLE IF NOT EXISTS registry_versions (kind TEXT NOT NULL,generation INTEGER NOT NULL,digest TEXT NOT NULL,PRIMARY KEY(kind,generation))"
    )


def identity(value):
    hasher, size = hashlib.sha256(), 0
    for chunk in json.JSONEncoder(sort_keys=True, separators=(",", ":"), allow_nan=False).iterencode(value):
        raw = chunk.encode()
        size += len(raw)
        if size > MAX_STRUCTURE_BYTES:
            raise RuntimeFault("capacity_exceeded", "Registry aggregate exceeds its structural byte limit")
        hasher.update(raw)
    return "sha256:" + hasher.hexdigest(), size


def save(db, kind, value):
    db.execute("SAVEPOINT registry_write")
    try:
        result = _save(db, kind, value)
        db.execute("RELEASE registry_write")
        return result
    except BaseException:
        db.execute("ROLLBACK TO registry_write")
        db.execute("RELEASE registry_write")
        raise


def _save(db, kind, value):
    steps = save_steps(db, kind, value)
    while True:
        try:
            next(steps)
        except StopIteration as done:
            return done.value


def save_steps(db, kind, value, *, measured=None):
    if kind not in COLLECTIONS or not isinstance(value, dict):
        raise RuntimeFault("invalid_input", "Unsupported registry document")
    checksum, size = measured or identity({"kind": kind, "document": value})
    previous = db.execute("SELECT kind FROM registry_documents WHERE digest=?", (checksum,)).fetchone()
    if previous:
        if previous[0] != kind:
            raise RuntimeFault("corrupt_store", "Registry identity belongs to another collection")
        return {"profile": PROFILE, "kind": kind, "digest": checksum}
    header = dict(value)
    if isinstance(header.get("projection"), dict):
        header["projection"] = dict(header["projection"])
    for path in COLLECTIONS[kind]:
        parent = header
        for key in path[:-1]:
            parent = parent.get(key)
            if not isinstance(parent, dict):
                break
        if not isinstance(parent, dict) or path[-1] not in parent:
            continue
        items = parent[path[-1]]
        if not isinstance(items, (dict, list)) or len(items) > REGISTRY_ENTRIES:
            raise RuntimeFault("invalid_input", "Invalid registry collection")
        collection = "/".join(path)
        ordered = sorted(items.items()) if isinstance(items, dict) else enumerate(items)
        parent[path[-1]] = {
            "$collection": collection,
            "kind": "mapping" if isinstance(items, dict) else "list",
            "count": len(items),
        }
        for position, (name, item) in enumerate(ordered):
            raw = dumps(item)
            if len(raw) > 2_000_000:
                raise RuntimeFault("capacity_exceeded", "Registry entry exceeds its leaf byte limit")
            key = digest(raw)
            old = db.execute("SELECT body FROM registry_values WHERE digest=?", (key,)).fetchone()
            if old is not None and bytes(old[0]) != raw:
                raise RuntimeFault("corrupt_store", "Registry entry digest differs")
            db.execute("INSERT OR IGNORE INTO registry_values VALUES(?,?)", (key, raw))
            if isinstance(items, list):
                name = (
                    str(item.get("symbol", item.get("source_id", position)))
                    if isinstance(item, dict)
                    else str(item)
                )
            db.execute(
                "INSERT INTO registry_members VALUES(?,?,?,?,?)",
                (checksum, collection, position, str(name), key),
            )
            yield
    raw = dumps(header)
    db.execute("INSERT INTO registry_documents VALUES(?,?,?,?,?)", (checksum, kind, raw, digest(raw), size))
    return {"profile": PROFILE, "kind": kind, "digest": checksum}


def stage_owned(store, model, kind, value, *, policy=None, budget=None, maintenance=None):
    """Prepare immutable metadata in bounded transactions before activation."""
    import sqlite3
    import time
    from threading import Lock
    from uuid import uuid4

    from ..engine.budget import Budget
    from .maintenance import Maintenance, begin
    from .reservations import Reservations

    measured = identity({"kind": kind, "document": value})
    checksum, size = measured
    with store.db(model) as db:
        if db.execute(
            "SELECT 1 FROM registry_documents WHERE digest=? AND kind=?", (checksum, kind)
        ).fetchone():
            return {"profile": PROFILE, "kind": kind, "digest": checksum}
    from .policy import CapacityPolicy

    policy = policy or (
        CapacityPolicy.restore(maintenance["policy"]) if maintenance else store.capacity_policy
    )
    manager_job = lease = None
    if budget is None:
        if maintenance is not None:
            manager_job, lease = begin(store, maintenance)
        else:
            context = store.revision(model, include_snapshot=False)["context"]
            job_id = "registry-" + hashlib.sha256(dumps([model, checksum, context])).hexdigest()
            manager_job = Maintenance(store)
            manager_job.create(job_id, model, "index", context, checksum, policy)
            lease = manager_job.claim(job_id, work=100_000_000, milliseconds=900000)
            if lease is None:
                raise RuntimeFault("resource_exhausted", "Registry indexing budget is exhausted")
        budget = Budget(lease["lease_work"], lease["lease_ms"] / 1000)
    started_work, success = time.monotonic(), False
    with store.lock:
        if not hasattr(store, "_registry_staging_locks"):
            store._registry_staging_locks = {}
        lock = store._registry_staging_locks.setdefault(model, Lock())
    reservation, connection, acquired, reserved = "registry-" + str(uuid4()), None, False, False
    manager = Reservations(store)
    try:
        budget.tick(max(1, size // 64))
        while not lock.acquire(timeout=0.1):
            budget.tick()
        acquired = True
        manager.acquire(reservation, model, "artifact_publication", size * 4 + 65536, policy)
        reserved = True
        path = store._path(model)
        stat = path.stat()
        connection = sqlite3.connect(path, isolation_level=None, timeout=2)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA trusted_schema=OFF")
        connection.execute("PRAGMA synchronous=FULL")
        connection.execute("PRAGMA wal_autocheckpoint=32")
        connection.execute(f"PRAGMA max_page_count={policy.model_storage_bytes // 4096}")
        with store.lock, store.transaction(connection):
            store.info(model)
            if connection.execute("SELECT 1 FROM registry_documents WHERE digest=?", (checksum,)).fetchone():
                success = True
                return {"profile": PROFILE, "kind": kind, "digest": checksum}
            connection.execute("DELETE FROM registry_members WHERE document=?", (checksum,))
        steps = save_steps(connection, kind, value, measured=measured)
        while True:
            with store.lock, store.transaction(connection):
                store.info(model)
                current = path.stat()
                if path.is_symlink() or (stat.st_dev, stat.st_ino) != (current.st_dev, current.st_ino):
                    raise RuntimeFault("gone", "Metadata storage changed during staging")
                started = time.monotonic()
                for _ in range(128):
                    budget.tick()
                    try:
                        next(steps)
                    except StopIteration as done:
                        success = True
                        return done.value
                    if time.monotonic() - started >= 0.05:
                        break
            time.sleep(0)
    finally:
        try:
            if connection is not None:
                connection.close()
        finally:
            try:
                # Budget/space refusal can occur before a reservation exists.
                # Cleanup must preserve that failure and release the model lock.
                if reserved:
                    manager.release(reservation)
            finally:
                if acquired:
                    lock.release()
                if manager_job is not None and lease is not None:
                    manager_job.finish(
                        lease["id"],
                        lease["lease"],
                        work=min(lease["lease_work"], budget.used),
                        milliseconds=min(
                            lease["lease_ms"], max(1, int((time.monotonic() - started_work) * 1000))
                        ),
                        checkpoint={"phase": "metadata_staging", "complete": success},
                        completed=success and maintenance is None,
                    )


def header(db, ref):
    if not isinstance(ref, dict) or set(ref) != {"profile", "kind", "digest"} or ref["profile"] != PROFILE:
        raise RuntimeFault("corrupt_store", "Invalid registry reference")
    row = db.execute(
        "SELECT kind,header,header_digest FROM registry_documents WHERE digest=?", (ref["digest"],)
    ).fetchone()
    if row is None or row[0] != ref["kind"] or digest(bytes(row[1])) != row[2]:
        raise RuntimeFault("index_pending", "Registry metadata needs checked reconstruction")
    return loads(row[1])


def members(db, ref, collection, *, after=-1, limit=100):
    meta = header(db, ref)
    for key in collection.split("/"):
        meta = meta.get(key) if isinstance(meta, dict) else None
    if meta is None and tuple(collection.split("/")) in COLLECTIONS[ref["kind"]]:
        meta = {"$collection": collection, "count": 0}
    if not isinstance(meta, dict) or meta.get("$collection") != collection:
        raise RuntimeFault("invalid_input", "Unknown registry collection")
    if type(after) is not int or after < -1 or type(limit) is not int or not 1 <= limit <= 100:
        raise RuntimeFault("invalid_input", "Invalid registry page bounds")
    count = db.execute(
        "SELECT count(*) FROM registry_members WHERE document=? AND collection=?", (ref["digest"], collection)
    ).fetchone()[0]
    if count != meta["count"]:
        raise RuntimeFault("index_pending", "Registry index is incomplete; its content is not empty")
    rows = db.execute(
        "SELECT m.position,m.name,m.digest,v.body FROM registry_members m LEFT JOIN registry_values v ON v.digest=m.digest WHERE m.document=? AND m.collection=? AND m.position>? ORDER BY m.position LIMIT ?",
        (ref["digest"], collection, after, limit),
    ).fetchall()
    result, size, last = [], 0, after
    for row in rows:
        raw = row[3]
        if raw is None or digest(bytes(raw)) != row[2]:
            raise RuntimeFault("corrupt_store", "Registry entry is missing or damaged")
        entry = {"name": row[1], "digest": row[2], "value": loads(raw)}
        length = len(dumps(entry))
        if size + length > 524288:
            if result:
                break
            entry = {
                "name": row[1],
                "digest": row[2],
                "value": None,
                "detail_required": True,
                "bytes": len(raw),
            }
            length = len(dumps(entry))
        result.append(entry)
        size += length
        last = row[0]
    return {
        "document": ref["digest"],
        "collection": collection,
        "items": result,
        "total": count,
        "complete": last + 1 >= count,
        "next_position": None if last + 1 >= count else last,
    }


def resolve(db, value):
    if not isinstance(value, dict) or value.get("profile") != PROFILE:
        return value
    result = header(db, value)
    for path in COLLECTIONS[value["kind"]]:
        parent = result
        for key in path[:-1]:
            parent = parent.get(key)
            if not isinstance(parent, dict):
                break
        if not isinstance(parent, dict) or path[-1] not in parent:
            continue
        meta = parent[path[-1]]
        rows = db.execute(
            "SELECT m.name,m.digest,v.body FROM registry_members m LEFT JOIN registry_values v ON v.digest=m.digest WHERE m.document=? AND m.collection=? ORDER BY m.position",
            (value["digest"], meta["$collection"]),
        )
        output = {} if meta["kind"] == "mapping" else []
        for name, key, raw in rows:
            if raw is None or digest(bytes(raw)) != key:
                raise RuntimeFault("corrupt_store", "Registry entry failed its digest")
            if isinstance(output, list):
                output.append(loads(raw))
            else:
                output[name] = loads(raw)
        if len(output) != meta["count"]:
            raise RuntimeFault("index_pending", "Registry collection is incomplete")
        parent[path[-1]] = output
    if identity({"kind": value["kind"], "document": result})[0] != value["digest"]:
        raise RuntimeFault("corrupt_store", "Registry document digest differs")
    return result


def capture(db, kind, generation, value):
    ref = save(db, kind, value)
    db.execute("INSERT OR IGNORE INTO registry_versions VALUES(?,?,?)", (kind, generation, ref["digest"]))
    old = db.execute(
        "SELECT digest FROM registry_versions WHERE kind=? AND generation=?", (kind, generation)
    ).fetchone()[0]
    if old != ref["digest"]:
        raise RuntimeFault("corrupt_store", "Immutable registry generation changed")
    return ref


def owned_save(store, db, kind, value, *, policy=None, generation=None):
    """Reserve model and installation growth before writing receiver-owned metadata."""
    from pathlib import Path
    from uuid import uuid4

    from .reservations import Reservations

    path = next(row[2] for row in db.execute("PRAGMA database_list") if row[1] == "main")
    model = Path(path).stem
    if store._path(model).absolute() != Path(path).absolute():
        raise RuntimeFault("invalid_data_path", "Registry metadata requires its owned model database")
    checksum, size = identity({"kind": kind, "document": value})
    exists = db.execute("SELECT 1 FROM registry_documents WHERE digest=?", (checksum,)).fetchone()
    amount = 65536 if exists else 4 * size + 65536
    reservations = Reservations(store)
    reservation = "registry-" + str(uuid4())
    reservations.acquire(reservation, model, "artifact_publication", amount, policy or store.capacity_policy)
    try:
        return capture(db, kind, generation, value) if generation is not None else save(db, kind, value)
    finally:
        # Callers hold Store.db's publication/deletion lock through commit.
        reservations.release(reservation)


def install(store, db, kind, generation, value, *, policy=None):
    """Persist one already-checked registry generation under captured growth limits."""
    from .policy import check_growth

    table = {"sources": "source_profiles", "language": "language_profiles"}[kind]
    old = db.execute(f"SELECT data FROM {table} ORDER BY generation DESC LIMIT 1").fetchone()
    previous = resolve(db, loads(old[0])) if old else {}
    policy = policy or store.capacity_policy
    if kind == "language":
        for path in COLLECTIONS[kind]:
            field = path[0]
            check_growth(
                "language_entries",
                previous.get(field, {}),
                value.get(field, {}),
                policy.language_entries,
                policy_revision=policy.identity,
            )
    else:
        check_growth(
            "source_identities",
            (p["source_id"] for p in previous.get("sources", [])),
            (p["source_id"] for p in value.get("sources", [])),
            policy.source_identities,
            policy_revision=policy.identity,
        )
    size = identity(value)[1]
    ref = owned_save(store, db, kind, value, policy=policy, generation=generation)
    raw = dumps(value) if size <= 262144 else dumps(ref)
    db.execute(f"INSERT INTO {table} VALUES(?,?)", (generation, raw))
    return ref


def install_ref(store, db, kind, generation, ref, *, policy=None):
    """Activate checked, staged metadata without decoding it under the write lock.

    References are receiver-owned capabilities; public input schemas do not
    accept them. The caller holds its revision/generation publication fence.
    """
    from .policy import CapacityViolation

    if ref.get("kind") != kind:
        raise RuntimeFault("corrupt_store", "Registry reference kind differs")
    header(db, ref)
    table = {"sources": "source_profiles", "language": "language_profiles"}[kind]
    old = db.execute(
        "SELECT digest FROM registry_versions WHERE kind=? ORDER BY generation DESC LIMIT 1", (kind,)
    ).fetchone()
    previous = old[0] if old else ""
    policy = policy or store.capacity_policy
    collections = [p[0] for p in COLLECTIONS[kind]] if kind == "language" else ["sources"]
    resource = "language_entries" if kind == "language" else "source_identities"
    limit = getattr(policy, resource)
    for collection in collections:
        counts = db.execute(
            "SELECT document,count(*) FROM registry_members WHERE document IN (?,?) AND collection=? GROUP BY document",
            (previous, ref["digest"], collection),
        ).fetchall()
        counts = dict(counts)
        current, proposed = counts.get(previous, 0), counts.get(ref["digest"], 0)
        if proposed > max(limit, current):
            raise CapacityViolation(
                resource, "model_growth", proposed, limit, current=current, policy_revision=policy.identity
            )
    db.execute("INSERT INTO registry_versions VALUES(?,?,?)", (kind, generation, ref["digest"]))
    db.execute(f"INSERT INTO {table} VALUES(?,?)", (generation, dumps(ref)))
    return ref


def page(db, kind, generation, collection, cursor=None, limit=100, *, owner=None):
    row = db.execute(
        "SELECT digest FROM registry_versions WHERE kind=? AND generation=?", (kind, generation)
    ).fetchone()
    if row is None:
        raise RuntimeFault("index_pending", "Registry generation is not indexed")
    ref = {"profile": PROFILE, "kind": kind, "digest": row[0]}
    position = -1
    if cursor is not None:
        try:
            token = json.loads(base64.urlsafe_b64decode(cursor))
            if (
                set(token) != {"digest", "collection", "generation", "position", "owner"}
                or token["digest"] != row[0]
                or token["generation"] != generation
                or token["collection"] != collection
                or token["owner"] != owner
            ):
                raise ValueError()
            position = token["position"]
        except (ValueError, TypeError):
            raise RuntimeFault(
                "stale_cursor", "Registry cursor belongs to another generation or collection"
            ) from None
    result = members(db, ref, collection, after=position, limit=limit)
    after = result.pop("next_position")
    result.update(
        generation=generation,
        next_cursor=None
        if after is None
        else base64.urlsafe_b64encode(
            dumps(
                {
                    "digest": row[0],
                    "collection": collection,
                    "generation": generation,
                    "position": after,
                    "owner": owner,
                }
            )
        ).decode(),
    )
    return result
