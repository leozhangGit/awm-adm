"""Owned SQLite registry and per-instance stores; one process owns the directory."""

import fcntl
import hashlib
import os
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from threading import RLock
from uuid import UUID, uuid4

from .protocol import RuntimeFault, dumps, loads

APPLICATION_ID = 0x41574D32
SCHEMA_VERSION = 20


def identifier(value):
    try:
        if str(UUID(value)) != value:
            raise ValueError
    except (ValueError, TypeError, AttributeError) as error:
        raise RuntimeFault("not_found", "Unknown instance") from error
    return value


def migrate(connection, kind):
    """Only owned databases migrate; each schema change is transactional."""
    app_id = connection.execute("PRAGMA application_id").fetchone()[0]
    version = connection.execute("PRAGMA user_version").fetchone()[0]
    tables = connection.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    if app_id != APPLICATION_ID and (app_id or version or tables):
        raise RuntimeFault("foreign_store", "Refusing a database not owned by AWM-ADM")
    if version > SCHEMA_VERSION or (version == 0 and tables):
        raise RuntimeFault("unsupported_store", "Unsupported database schema")
    connection.execute("BEGIN IMMEDIATE")
    try:
        if version < 1:
            connection.execute(f"PRAGMA application_id={APPLICATION_ID}")
            if kind == "registry":
                connection.execute(
                    "CREATE TABLE instances (id TEXT PRIMARY KEY, name TEXT NOT NULL, status TEXT NOT NULL)"
                )
            else:
                connection.execute(
                    "CREATE TABLE state (id INTEGER PRIMARY KEY CHECK(id=1), context BLOB NOT NULL, mode TEXT NOT NULL, active TEXT NOT NULL)"
                )
                connection.execute(
                    "CREATE TABLE versions (root TEXT PRIMARY KEY, payload BLOB NOT NULL, digest TEXT NOT NULL)"
                )
        if version < 2:
            if kind == "registry":
                connection.execute(
                    "CREATE TABLE components (role TEXT PRIMARY KEY, generation TEXT NOT NULL, token TEXT NOT NULL, expires REAL NOT NULL)"
                )
            else:
                connection.execute(
                    "CREATE TABLE runs (id TEXT PRIMARY KEY, generation TEXT NOT NULL, token TEXT NOT NULL, expires REAL NOT NULL, status TEXT NOT NULL, query BLOB NOT NULL, context BLOB NOT NULL, result BLOB)"
                )
        if version < 3:
            from ..application.schema import extend

            extend(connection, kind)
        if version < 4:
            from ..learning.schema import extend as learning_extend

            learning_extend(connection, kind)
        if version < 5:
            from ..language.schema import extend as language_extend

            language_extend(connection, kind)
        if version < 6:
            from ..sources.schema import extend as source_extend

            source_extend(connection, kind)
        if version < 7:
            from ..feeds.schema import extend as feed_extend

            feed_extend(connection, kind)
        if version < 8:
            from ..application.admin_schema import extend as admin_extend

            admin_extend(connection, kind)
        if version < 9:
            from ..allowances.schema import extend as spending_extend

            spending_extend(connection, kind)
        if version < 10:
            from ..conversations.schema import extend as conversation_extend

            conversation_extend(connection, kind)
        if version < 11:
            from ..conversations.ask_schema import extend as ask_extend

            ask_extend(connection, kind)
        if version < 12:
            from ..teaching.schema import extend as teaching_extend

            teaching_extend(connection, kind)
        if version < 13:
            from ..teaching.execution_schema import extend as execution_extend

            execution_extend(connection, kind)
        if version < 14:
            from ..intake.schema import extend as intake_extend

            intake_extend(connection, kind)
        if version < 15:
            from ..lifecycle.schema import extend as lifecycle_extend

            lifecycle_extend(connection, kind)
        if version < 16:
            from ..interaction.schema import extend as interaction_extend

            interaction_extend(connection, kind)
        if version < 17 and kind == "registry":
            connection.execute("UPDATE installation_upgrade SET target=17,status='migrating' WHERE id=1")
            connection.execute(
                "CREATE TABLE local_workspace (id INTEGER PRIMARY KEY CHECK(id=1), identity TEXT NOT NULL)"
            )
            connection.execute("INSERT INTO local_workspace VALUES(1,?)", (str(uuid4()),))
            # Historical credentials/provenance remain intact but no longer gate public access.
            connection.execute("UPDATE credentials SET revoked=1")
            connection.execute("DELETE FROM auth_tickets")
        if version < 18 and kind == "registry":
            connection.execute("UPDATE installation_upgrade SET target=18,status='migrating' WHERE id=1")
        if version < 19 and kind == "registry":
            connection.execute("UPDATE installation_upgrade SET target=19,status='migrating' WHERE id=1")
            connection.execute(
                "CREATE TABLE service_settings (id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL DEFAULT 0, body BLOB)"
            )
            connection.execute("INSERT INTO service_settings(id) VALUES(1)")
        if version < 20 and kind == "registry":
            from ..capacity.reservations import extend as capacity_extend

            capacity_extend(connection)
            connection.execute("UPDATE installation_upgrade SET target=20,status='migrating' WHERE id=1")
        if version < 20 and kind != "registry":
            from ..capacity.artifacts import extend as artifact_extend
            from ..capacity.queues import extend as queue_extend

            artifact_extend(connection)
            queue_extend(connection)
        # Existing model payloads stay schema 19 until the checked reference
        # cutover commits. New empty stores can begin at schema 20 directly.
        target = 19 if kind != "registry" and 0 < version < 20 else SCHEMA_VERSION
        connection.execute(f"PRAGMA user_version={target}")
        connection.commit()
    except BaseException:
        connection.rollback()
        raise


class Store:
    def __init__(self, root, limits, *, capacity_policy=None):
        self.root = Path(root).absolute()
        self.limits = limits
        self.capacity_policy = capacity_policy
        if capacity_policy is not None:
            self.limits = type(limits).model_validate(
                limits.model_dump()
                | {
                    "instance_storage_bytes": capacity_policy.model_storage_bytes,
                    "installation_storage_bytes": capacity_policy.installation_storage_bytes,
                }
            )
        self.lock = RLock()
        self.generation = str(uuid4())
        self.closed = False
        self._owner = None
        try:
            if self.root.is_symlink():
                raise RuntimeFault("invalid_data_path", "Data directory must not be a symlink")
            self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
            self._owner = os.open(self.root / ".owner.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
            try:
                fcntl.flock(self._owner, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise RuntimeFault("already_owned", "Another app process owns this data directory") from error
            marker = self.root / ".awm-adm-v2"
            if not marker.exists():
                if set(p.name for p in self.root.iterdir()) != {".owner.lock"}:
                    raise RuntimeFault("foreign_store", "Use an empty AWM-ADM data directory")
                marker.write_text("awm-adm-store/2\n")
            if marker.is_symlink() or marker.read_text() != "awm-adm-store/2\n":
                raise RuntimeFault("foreign_store", "Invalid AWM-ADM data marker")
            if not (self.root / "registry.db").exists() and any(self.root.glob("*.db*")):
                raise RuntimeFault("corrupt_store", "Registry is missing from an existing installation")
            with self.db() as connection:
                migrate(connection, "registry")
                if connection.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                    raise RuntimeFault("corrupt_store", "Registry failed integrity checks")
                saved = connection.execute("SELECT body FROM service_settings WHERE id=1").fetchone()
                if saved and saved[0]:
                    from ..capacity.policy import CapacityPolicy

                    capacity = loads(saved[0]).get("capacity")
                    if capacity:
                        policy = CapacityPolicy.model_validate(capacity)
                        self.capacity_policy = policy
                        self.limits = type(self.limits).model_validate(
                            self.limits.model_dump()
                            | {
                                "instance_storage_bytes": policy.model_storage_bytes,
                                "installation_storage_bytes": policy.installation_storage_bytes,
                            }
                        )
            self.reconcile()
            # No runtime/coordinator exists until every model has migrated and rechecked.
            with self.db() as connection, self.transaction(connection):
                connection.execute("UPDATE installation_upgrade SET status='ready' WHERE id=1")
        except BaseException:
            self.close()
            raise

    def _path(self, instance=None):
        return self.root / ("registry.db" if instance is None else f"{identifier(instance)}.db")

    @contextmanager
    def db(self, instance=None, *, create=False):
        with self.lock:
            if self.closed:
                raise RuntimeFault("stopped", "Store is closed")
            if instance:
                # Every per-model read/write shares this fence with deletion.
                with self.db() as registry:
                    state = registry.execute(
                        "SELECT status FROM instances WHERE id=?", (identifier(instance),)
                    ).fetchone()
                if state and state[0] in ("deleting", "deleted"):
                    raise RuntimeFault("gone", "Model deletion is in progress or complete")
            path = self._path(instance)
            if path.is_symlink():
                raise RuntimeFault("invalid_data_path", "Database path must not be a symlink")
            if instance and not create and not path.is_file():
                raise RuntimeFault("corrupt_store", "Registered instance store is missing")
            connection = sqlite3.connect(path, timeout=2, isolation_level=None)
            connection.row_factory = sqlite3.Row
            try:
                app_id = connection.execute("PRAGMA application_id").fetchone()[0]
                occupied = connection.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
                if app_id != APPLICATION_ID and (app_id or occupied):
                    raise RuntimeFault("foreign_store", "Refusing a database not owned by AWM-ADM")
                connection.execute("PRAGMA foreign_keys=ON")
                connection.execute("PRAGMA trusted_schema=OFF")
                connection.execute("PRAGMA journal_mode=WAL")
                connection.execute("PRAGMA synchronous=FULL")
                connection.execute("PRAGMA wal_autocheckpoint=32")
                maximum = (
                    self.limits.instance_storage_bytes if instance else self.limits.installation_storage_bytes
                )
                connection.execute(f"PRAGMA max_page_count={maximum // 4096}")
                yield connection
            finally:
                connection.close()

    @staticmethod
    @contextmanager
    def transaction(connection):
        connection.execute("BEGIN IMMEDIATE")
        try:
            yield
            connection.commit()
        except BaseException:
            connection.rollback()
            raise

    @contextmanager
    def read_db(self, instance, *, thread_handoff=False):
        """A WAL read snapshot with short ownership fences, without a global lock.

        Large immutable metadata decoding must not block unrelated status/serving.
        A concurrent deletion invalidates the read before returning its value.
        A streamed consumer may resume serially on another worker thread; it
        still owns this connection exclusively and never runs concurrent calls.
        """
        with self.lock:
            self.info(instance)
            path = self._path(instance)
            stat = path.stat()
            if path.is_symlink():
                raise RuntimeFault("invalid_data_path", "Read database path is linked")
            connection = sqlite3.connect(
                path.as_uri() + "?mode=ro",
                uri=True,
                isolation_level=None,
                timeout=2,
                check_same_thread=not thread_handoff,
            )
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA query_only=ON")
            connection.execute("PRAGMA trusted_schema=OFF")
            connection.execute("BEGIN")
        try:
            yield connection
            with self.lock:
                self.info(instance)
                current = path.stat()
                if path.is_symlink() or (stat.st_dev, stat.st_ino) != (current.st_dev, current.st_ino):
                    raise RuntimeFault("gone", "Model storage changed during the read")
        finally:
            connection.close()

    def capacity(self, extra):
        from ..capacity.reservations import gateway_charge, outstanding

        size = self.disk_usage()
        with self.db() as db:
            held = outstanding(db) + gateway_charge(db)
        # Reserve room for both database and temporary journal pages.
        if size + held + 2 * extra + 65_536 > self.limits.installation_storage_bytes:
            raise RuntimeFault("resource_exhausted", "Installation storage allowance is exhausted")

    def disk_usage(self, instance=None):
        """Allocated file bytes, including WAL and private staging; never follow links."""
        if instance is not None:
            identifier(instance)
        total = 0
        for directory, dirs, files in os.walk(self.root, followlinks=False):
            dirs[:] = [name for name in dirs if not (Path(directory) / name).is_symlink()]
            for name in files:
                path = Path(directory) / name
                if path.is_symlink():
                    raise RuntimeFault("invalid_data_path", "Store contains a symbolic link")
                if instance is None or name.startswith(instance + ".") or instance in path.parts:
                    total += path.stat().st_size
        return total

    def reserve(self, name, *, operation_id=None):
        if not isinstance(name, str) or not 1 <= len(name) <= 128 or any(ord(c) < 32 for c in name):
            raise RuntimeFault("invalid_input", "Instance name must contain 1–128 printable characters")
        with self.db() as connection, self.transaction(connection):
            if (
                connection.execute(
                    "SELECT count(*) FROM instances WHERE status NOT IN ('deleting','deleted')"
                ).fetchone()[0]
                >= self.limits.max_adms
            ):
                raise RuntimeFault("resource_exhausted", "Instance limit reached")
            self.capacity(65_536)
            key = str(uuid4())
            connection.execute("INSERT INTO instances VALUES (?,?,?)", (key, name, "creating"))
            if operation_id is not None:
                linked = connection.execute(
                    "UPDATE operations SET adm=? WHERE id=? AND kind='create' AND status='running' AND adm IS NULL",
                    (key, operation_id),
                )
                if linked.rowcount != 1:
                    raise RuntimeFault("stale_context", "Creation operation is no longer current")
            return key

    def install(self, key, prepared, mode):
        context = dict(prepared["context"])
        context.update(instance_id=key, persistence="sqlite", background_learning=False)
        packed = prepared["snapshot"]
        from ..engine.snapshots import SnapshotPackage

        size = (
            len(packed.manifest) + sum(packed.files.size(k) for k in packed.files)
            if isinstance(packed, SnapshotPackage)
            else len(dumps(packed))
        )
        if size * 2 + 65_536 > self.limits.instance_storage_bytes:
            raise RuntimeFault("resource_exhausted", "Initial model exceeds instance storage allowance")
        with self.lock:
            if self.info(key)["status"] != "creating":
                raise RuntimeFault("stale_context", "Instance initialization is no longer current")
            self.capacity(size)
            with self.db(key, create=True) as connection:
                migrate(connection, "instance")
                with self.transaction(connection):
                    payload = self.persist_snapshot(connection, key, packed)
                    connection.execute(
                        "INSERT INTO versions VALUES (?,?,?)",
                        (context["theory_version"], payload, hashlib.sha256(payload).hexdigest()),
                    )
                    connection.execute(
                        "INSERT INTO state VALUES (1,?,?,?)",
                        (dumps(context), mode, context["theory_version"]),
                    )
            # Separate durable intent completion; restart reconciles a committed instance.
            with self.db() as connection:
                connection.execute(
                    "UPDATE instances SET status='ready' WHERE id=? AND status='creating'", (key,)
                )
        return self.info(key)

    def failed_creation(self, key):
        if self._path(key).exists():
            # A per-instance commit may have succeeded before registry completion
            # failed. Keep the intent for startup reconciliation, never hide it.
            return
        with self.db() as connection:
            connection.execute(
                "UPDATE instances SET status='failed' WHERE id=? AND status='creating'", (key,)
            )

    def list(self):
        with self.db() as connection:
            return [
                dict(row)
                for row in connection.execute(
                    "SELECT * FROM instances WHERE status NOT IN ('deleting','deleted') ORDER BY rowid"
                )
            ]

    def info(self, key):
        identifier(key)
        with self.db() as connection:
            row = connection.execute("SELECT * FROM instances WHERE id=?", (key,)).fetchone()
        if row is None:
            raise RuntimeFault("not_found", "Unknown instance")
        if row["status"] in ("deleting", "deleted"):
            raise RuntimeFault("gone", "Model deletion is in progress or complete")
        result = dict(row)
        if row["status"] == "ready":
            with self.db(key) as connection:
                state = connection.execute("SELECT context, mode FROM state WHERE id=1").fetchone()
                if state is None:
                    raise RuntimeFault("corrupt_store", "Instance has no active state")
                result.update(loads(state["context"]), mode=state["mode"])
        return result

    def snapshot(self, key):
        from ..capacity.artifacts import ArtifactRepository

        if self.info(key)["status"] != "ready":
            raise RuntimeFault("not_ready", "Instance is not ready")
        with self.db(key) as connection:
            row = connection.execute(
                "SELECT v.* FROM versions v JOIN state s ON s.active=v.root WHERE s.id=1"
            ).fetchone()
            if row is None or hashlib.sha256(row["payload"]).hexdigest() != row["digest"]:
                raise RuntimeFault("corrupt_store", "Stored model failed its content digest")
            return ArtifactRepository(connection).snapshot(row["payload"], row["digest"])

    def persist_snapshot(self, db, key, packed, *, policy=None):
        """Publication callers keep root/reference updates in their transaction."""
        from ..capacity.artifacts import ArtifactRepository
        from ..capacity.policy import CapacityPolicy, CapacityViolation, check_growth, snapshot_sizes
        from ..capacity.reservations import Reservations
        from .protocol import unpack

        package = unpack(packed)
        staged = getattr(package, "stored_reference", None)
        if staged is not None:
            if staged[0] is not self or staged[1] != key:
                raise RuntimeFault("invalid_input", "Staged publication belongs to a different model")
            policy = staged[3]
        repo = ArtifactRepository(db)
        policy = (
            policy
            or getattr(self, "capacity_policy", None)
            or CapacityPolicy(
                model_storage_bytes=self.limits.instance_storage_bytes,
                installation_storage_bytes=self.limits.installation_storage_bytes,
            )
        )
        import json

        manifest = json.loads(package.manifest)
        old = db.execute(
            "SELECT payload FROM revisions WHERE id=(SELECT revision FROM control WHERE id=1)"
        ).fetchone()
        old_symbols, old_artifacts, old_facts = [], [], []
        old_sizes = (0, 0)
        if old is not None:
            reference = loads(old[0])
            if reference.get("profile") == "adm-artifact-revision/1":
                previous = reference["manifest"]
                old_symbols = [
                    r[0] for r in db.execute("SELECT symbol FROM model_symbols WHERE manifest=?", (previous,))
                ]
                old_artifacts = [
                    r[0]
                    for r in db.execute("SELECT digest FROM model_inventories WHERE manifest=?", (previous,))
                ]
                old_facts = [
                    r[0]
                    for r in db.execute("SELECT symbol FROM model_fact_symbols WHERE manifest=?", (previous,))
                ]
                old_header = loads(
                    db.execute(
                        "SELECT body FROM model_manifest_meta WHERE manifest=?", (previous,)
                    ).fetchone()[0]
                )
                old_bytes = db.execute(
                    "SELECT coalesce(sum(bytes),0) FROM model_inventories WHERE manifest=?", (previous,)
                ).fetchone()[0]
                old_sizes = snapshot_sizes(
                    old_header,
                    old_bytes,
                    len(old_artifacts),
                    (reference.get("envelope") or {}).get("required_features", []),
                )
        new_symbols = json.loads(
            package.files["artifacts/" + manifest["theory_root"].split(":")[1] + ".json"]
        )["declarations"]
        check_growth(
            "declarations", old_symbols, new_symbols, policy.declarations, policy_revision=policy.identity
        )
        check_growth(
            "artifacts",
            old_artifacts,
            (e["digest"] for e in manifest["files"]),
            policy.artifacts,
            policy_revision=policy.identity,
        )
        if staged is not None:
            new_facts = [
                r[0]
                for r in db.execute(
                    "SELECT symbol FROM model_fact_symbols WHERE manifest=?", (staged[2]["manifest"],)
                )
            ]
        else:
            from ..capacity.views import is_fact_binding
            from ..engine.snapshots import artifact_path

            support = json.loads(package.files[artifact_path(manifest["provenance_root"])])["declarations"]
            new_facts = []
            for symbol, origin in support.items():
                evidence = json.loads(package.files[artifact_path(origin)])["evidence"]
                if any(is_fact_binding(json.loads(package.files[artifact_path(e)])) for e in evidence):
                    new_facts.append(symbol)
        check_growth("facts", old_facts, new_facts, policy.facts, policy_revision=policy.identity)
        features = getattr(package, "features", None)
        if features is None:
            features = packed.get("required_features", []) if isinstance(packed, dict) else []
        sizes = snapshot_sizes(
            {k: v for k, v in manifest.items() if k != "files"},
            sum(e["bytes"] for e in manifest["files"]),
            len(manifest["files"]),
            features,
        )
        for resource, previous_size, size in zip(
            ("snapshot_payload_bytes", "snapshot_archive_bytes"), old_sizes, sizes
        ):
            maximum = getattr(policy, resource)
            if size > max(previous_size, maximum):
                raise CapacityViolation(
                    resource,
                    "model_growth",
                    size,
                    maximum,
                    current=previous_size,
                    policy_revision=policy.identity,
                )
        from ..engine.artifacts import digest

        if staged is not None:
            if staged[2]["manifest"] != digest(package.manifest):
                raise RuntimeFault("corrupt_store", "Staged publication manifest changed")
            raw = dumps(staged[2])
            package.close()
            return raw

        needed = sum(
            e["bytes"]
            for e in manifest["files"]
            if not db.execute("SELECT 1 FROM model_artifacts WHERE digest=?", (e["digest"],)).fetchone()
        )
        if not db.execute(
            "SELECT 1 FROM model_artifacts WHERE digest=?", (digest(package.manifest),)
        ).fetchone():
            needed += len(package.manifest)
        reservation = str(uuid4())
        reservations = Reservations(self)
        # SQLite payload/index/WAL overhead is conservatively reserved before writes.
        reservations.acquire(
            reservation, key, "artifact_publication", 2 * needed + len(package.files) * 512 + 65_536, policy
        )
        try:
            from ..engine.streams import StreamPackage

            if isinstance(package, StreamPackage):
                from .protocol import temporal_features

                return dumps(repo.save_package(package, features=temporal_features(package)))
            return dumps(repo.save(packed))
        finally:
            # db() holds the store lock through the caller's transaction; nobody
            # can consume the released space before its commit/rollback completes.
            reservations.release(reservation)
            if hasattr(package, "close"):
                package.close()

    def claim(self, key, query, context, seconds):
        with self.db(key) as connection, self.transaction(connection):
            connection.execute(
                "UPDATE runs SET status='interrupted', result=NULL WHERE status='running' AND expires<=?",
                (time.time(),),
            )
            count = connection.execute("SELECT count(*) FROM runs WHERE status='running'").fetchone()[0]
            if count >= self.limits.queue_items_per_adm:
                raise RuntimeFault("resource_exhausted", "Active run limit reached")
            active = connection.execute("SELECT count(*) FROM runs WHERE status='running'").fetchone()[0]
            if active >= self.limits.serving_processes:
                raise RuntimeFault("busy", "Instance compute capacity is occupied")
            self.capacity(len(dumps(query)) + len(dumps(context)))
            lease = {
                "id": str(uuid4()),
                "generation": self.generation,
                "token": str(uuid4()),
                "expires": time.time() + seconds,
            }
            connection.execute(
                "INSERT INTO runs VALUES (?,?,?,?,?,?,?,NULL)",
                (*lease.values(), "running", dumps(query), dumps(context)),
            )
            return lease

    def finish(self, key, lease, result, status="completed"):
        data = dumps(result)
        with self.db(key) as connection, self.transaction(connection):
            active = connection.execute("SELECT context FROM state WHERE id=1").fetchone()
            pinned = connection.execute("SELECT context FROM runs WHERE id=?", (lease["id"],)).fetchone()
            if (
                pinned is not None
                and loads(active["context"])["policy_epoch"] != loads(pinned["context"])["policy_epoch"]
            ):
                raise RuntimeFault("stale_context", "Owner context changed during operator computation")
            self.capacity(len(data))
            changed = connection.execute(
                "UPDATE runs SET status=?, result=? WHERE id=? AND generation=? AND token=? AND status='running' AND expires>?",
                (status, data, lease["id"], self.generation, lease["token"], time.time()),
            ).rowcount
            if not changed or lease["generation"] != self.generation:
                raise RuntimeFault("stale_lease", "Run publication authority is stale")

    def abandon(self, key, lease, reason):
        with self.db(key) as connection:
            connection.execute(
                "UPDATE runs SET status=?, result=NULL WHERE id=? AND token=? AND generation=? AND status='running'",
                (reason, lease["id"], lease["token"], self.generation),
            )

    def run_info(self, key, run_id):
        self.info(key)
        with self.db(key) as connection:
            row = connection.execute(
                "SELECT id,status,context,result FROM runs WHERE id=?", (identifier(run_id),)
            ).fetchone()
        if row is None:
            raise RuntimeFault("not_found", "Unknown run")
        return {
            "id": row["id"],
            "status": row["status"],
            "context": loads(row["context"]),
            "result": loads(row["result"]) if row["result"] else None,
        }

    def component_claim(self, role):
        if role not in ("worker", "gateway"):
            raise RuntimeFault("invalid_input", "Unknown component")
        token = str(uuid4())
        with self.db() as connection:
            connection.execute(
                "INSERT OR REPLACE INTO components VALUES (?,?,?,?)",
                (role, self.generation, token, time.time() + 15),
            )
        return {"role": role, "generation": self.generation, "token": token}

    def component_renew(self, lease):
        if lease["generation"] != self.generation:
            raise RuntimeFault("stale_lease", "Component must obtain a new lease")
        with self.db() as connection:
            now = time.time()
            changed = connection.execute(
                "UPDATE components SET expires=? WHERE role=? AND generation=? AND token=? AND expires>?",
                (now + 15, lease["role"], self.generation, lease["token"], now),
            ).rowcount
            if not changed or lease["generation"] != self.generation:
                raise RuntimeFault("stale_lease", "Component must obtain a new lease")
        return {"status": "idle", "jobs_available": False, "learning_implemented": False}

    def components(self):
        with self.db() as connection:
            rows = {row["role"]: row for row in connection.execute("SELECT * FROM components")}
        return {
            role: bool(
                role in rows
                and rows[role]["generation"] == self.generation
                and rows[role]["expires"] > time.time()
            )
            for role in ("worker", "gateway")
        }

    def reconcile(self):
        from .output import reconcile as reconcile_outputs

        reconcile_outputs(self)
        with self.db() as connection:
            connection.execute("DELETE FROM components")
        for row in self.list():
            if row["status"] not in ("creating", "ready"):
                if self._path(row["id"]).is_file():
                    with self.db(row["id"]) as connection:
                        migrate(connection, "instance")
                        from ..capacity.migration import migrate_owned

                        migrate_owned(self, row["id"], connection)
                continue
            key = row["id"]
            if not self._path(key).is_file():
                if row["status"] == "creating":
                    self.failed_creation(key)
                    continue
                raise RuntimeFault("corrupt_store", "Registered instance store is missing")
            with self.db(key) as connection:
                migrate(connection, "instance")
                from ..capacity.migration import migrate_owned

                migrate_owned(self, key, connection)
                if connection.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                    raise RuntimeFault("corrupt_store", "Instance failed integrity checks")
                state = connection.execute("SELECT context FROM state WHERE id=1").fetchone()
                if state is not None and loads(state["context"])["instance_id"] != key:
                    raise RuntimeFault("corrupt_store", "Instance identity differs from registry")
                connection.execute("UPDATE runs SET status='interrupted', result=NULL WHERE status='running'")
            if row["status"] == "creating":
                with self.db() as connection:
                    connection.execute(
                        "UPDATE instances SET status=? WHERE id=?", ("ready" if state else "failed", key)
                    )
            if state:
                # Authenticate the active root and inventory without packing all
                # payloads into base64. Every execution still cold-checks content.
                from ..capacity.artifacts import ArtifactRepository
                from ..engine.structural import read_structure

                with self.db(key) as connection:
                    active = connection.execute(
                        "SELECT v.payload,v.digest FROM versions v JOIN state s ON s.active=v.root WHERE s.id=1"
                    ).fetchone()
                    if not active or hashlib.sha256(active[0]).hexdigest() != active[1]:
                        raise RuntimeFault("corrupt_store", "Active model root failed its digest")
                    package = ArtifactRepository(connection).package(loads(active[0]))
                    manifest = read_structure(package.manifest, "snapshot_manifest")
                    if len(package.files) != len(manifest["files"]):
                        raise RuntimeFault("corrupt_store", "Active artifact inventory is incomplete")
            elif row["status"] == "ready":
                raise RuntimeFault("corrupt_store", "Instance state is missing")
        # Exclusive installation ownership and SQLite recovery establish that no
        # prior process can still commit a short artifact publication. Committed
        # bytes are now measured; rolled-back writes need no reservation. Other
        # staging/unknown reservations remain held until their own reconciliation.
        with self.db() as connection:
            connection.execute(
                "UPDATE capacity_reservations SET status='released' "
                "WHERE status='held' AND purpose='artifact_publication'"
            )

    def close(self):
        with self.lock:
            self.closed = True
            if self._owner is not None:
                os.close(self._owner)
                self._owner = None
