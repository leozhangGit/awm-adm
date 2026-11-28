"""Per-model exact-byte artifact storage and compact immutable revision references.

Only this storage boundary resolves references. Public/provider input never selects
an arbitrary database, path or trusted validation status.
"""

import base64
import hashlib
import json
from contextlib import contextmanager, nullcontext

from ..engine.artifact_views import SnapshotFiles
from ..engine.artifacts import digest
from ..runtime.protocol import RuntimeFault, dumps, loads, unpack

REFERENCE = "adm-artifact-revision/1"
STREAM_CONTEXT = "adm-stream-context/1"


def extend(db):
    from .registries import extend as registry_extend
    from .views import extend as view_extend

    db.execute("""CREATE TABLE IF NOT EXISTS model_artifacts (
        digest TEXT PRIMARY KEY, bytes INTEGER NOT NULL, payload BLOB NOT NULL,
        CHECK(bytes=length(payload)))""")
    db.execute("""CREATE TABLE IF NOT EXISTS model_inventories (
        manifest TEXT NOT NULL, position INTEGER NOT NULL, digest TEXT NOT NULL,
        role TEXT NOT NULL, path TEXT NOT NULL, bytes INTEGER NOT NULL,
        PRIMARY KEY(manifest,position), UNIQUE(manifest,digest), UNIQUE(manifest,path),
        FOREIGN KEY(manifest) REFERENCES model_artifacts(digest),
        FOREIGN KEY(digest) REFERENCES model_artifacts(digest))""")
    db.execute("CREATE INDEX IF NOT EXISTS model_inventory_role ON model_inventories(manifest,role,position)")
    db.execute("""CREATE TABLE IF NOT EXISTS artifact_conversion (
        kind TEXT NOT NULL, identity TEXT NOT NULL, original_digest TEXT NOT NULL,
        reference BLOB NOT NULL, PRIMARY KEY(kind,identity))""")
    view_extend(db)
    registry_extend(db)


class ArtifactRepository:
    def __init__(self, db):
        self.db = db

    def put(self, raw):
        if type(raw) is not bytes:
            raise RuntimeFault("corrupt_store", "Artifacts require exact bytes")
        key = digest(raw)
        old = self.db.execute("SELECT bytes,payload FROM model_artifacts WHERE digest=?", (key,)).fetchone()
        if old is not None:
            if old[0] != len(raw) or bytes(old[1]) != raw:
                raise RuntimeFault("corrupt_store", "Stored artifact differs from its digest")
        else:
            self.db.execute("INSERT INTO model_artifacts VALUES(?,?,?)", (key, len(raw), raw))
        return key

    def get(self, key):
        row = self.db.execute("SELECT bytes,payload FROM model_artifacts WHERE digest=?", (key,)).fetchone()
        if row is None:
            raise RuntimeFault("corrupt_store", "Referenced artifact is missing")
        raw = bytes(row[1])
        if len(raw) != row[0] or digest(raw) != key:
            raise RuntimeFault("corrupt_store", "Referenced artifact failed its digest")
        return raw

    def put_stream(self, key, length, source):
        """Store a checked byte stream atomically without an in-memory payload copy."""
        from ..engine.candidates import hash_id
        from ..engine.structural import MAX_STRUCTURE_BYTES

        hash_id(key)
        if type(length) is not int or not 0 < length <= MAX_STRUCTURE_BYTES:
            raise RuntimeFault("invalid_input", "Invalid artifact byte count")
        self.db.execute("SAVEPOINT artifact_write")
        try:
            old = self.db.execute("SELECT rowid,bytes FROM model_artifacts WHERE digest=?", (key,)).fetchone()
            if old is not None:
                if old[1] != length:
                    raise RuntimeFault("corrupt_store", "Artifact digest has a different length")
                with self.open_blob(key):
                    pass
                blob = None
            else:
                cursor = self.db.execute(
                    "INSERT INTO model_artifacts VALUES(?,?,zeroblob(?))", (key, length, length)
                )
                blob = self.db.blobopen("model_artifacts", "payload", cursor.lastrowid)
            try:
                hasher, actual = hashlib.sha256(), 0
                while chunk := source.read(262144):
                    actual += len(chunk)
                    if actual > length:
                        raise RuntimeFault("corrupt_store", "Artifact exceeds its declared bytes")
                    hasher.update(chunk)
                    if blob is not None:
                        blob.write(chunk)
                if actual != length or "sha256:" + hasher.hexdigest() != key:
                    raise RuntimeFault("corrupt_store", "Artifact stream failed its digest or size")
            finally:
                if blob is not None:
                    blob.close()
            self.db.execute("RELEASE artifact_write")
        except BaseException:
            self.db.execute("ROLLBACK TO artifact_write")
            self.db.execute("RELEASE artifact_write")
            raise
        return key

    def package(self, reference):
        """An immutable owned view for local checking/export, scoped to one manifest."""
        from ..engine.streams import StreamPackage

        if (
            not isinstance(reference, dict)
            or set(reference) != {"profile", "manifest", "envelope"}
            or reference["profile"] != REFERENCE
        ):
            raise RuntimeFault("corrupt_store", "Invalid stored snapshot reference")
        raw = self.get(reference["manifest"])
        return StreamPackage(raw, StoredFiles(self, reference["manifest"]))

    def save_package(self, package, *, features=()):
        """Stage exact portable bytes; the caller performs cold admission before activation."""
        import io

        from ..engine.artifact_views import SnapshotFiles
        from ..engine.snapshots import ROLES, artifact_path
        from ..engine.streams import MAX_PAYLOAD
        from ..engine.structural import read_structure

        if list(features) not in ([], ["temporal-evidence/1"]):
            raise RuntimeFault("invalid_input", "Unsupported snapshot features")
        manifest = read_structure(package.manifest, "snapshot_manifest")
        entries = manifest["files"]
        if sum(e["bytes"] for e in entries) > MAX_PAYLOAD:
            raise RuntimeFault("resource_exhausted", "Snapshot payload exceeds its structural bound")
        keys, paths, rows = set(), set(), []
        manifest_id = digest(package.manifest)
        for i, e in enumerate(entries):
            key, path = e["digest"], e["path"]
            if key in keys or path in paths or path != artifact_path(key) or e["role"] not in ROLES:
                raise RuntimeFault("corrupt_store", "Invalid snapshot artifact inventory")
            with (
                package.files.open(path)
                if isinstance(package.files, SnapshotFiles)
                else io.BytesIO(package.files[path])
            ) as source:
                self.put_stream(key, e["bytes"], source)
            keys.add(key)
            paths.add(path)
            rows.append((manifest_id, i, key, e["role"], path, e["bytes"]))
        if paths != set(package.files):
            raise RuntimeFault("corrupt_store", "Snapshot contains unlisted artifacts")
        self.put(package.manifest)
        self.db.execute("DELETE FROM model_inventories WHERE manifest=?", (manifest_id,))
        self.db.executemany("INSERT INTO model_inventories VALUES(?,?,?,?,?,?)", rows)
        from .views import rebuild

        rebuild(self.db, manifest_id)
        return {
            "profile": REFERENCE,
            "manifest": manifest_id,
            "envelope": {"profile": STREAM_CONTEXT, "required_features": list(features)},
        }

    @contextmanager
    def open_blob(self, key):
        """Constant-memory exact-byte read; authenticate before yielding any bytes."""
        row = self.db.execute("SELECT rowid,bytes FROM model_artifacts WHERE digest=?", (key,)).fetchone()
        if row is None:
            raise RuntimeFault("not_found", "Artifact is not retained")
        with self.db.blobopen("model_artifacts", "payload", row[0], readonly=True) as blob:
            if len(blob) != row[1]:
                raise RuntimeFault("corrupt_store", "Artifact byte count differs")
            checksum = hashlib.sha256()
            while chunk := blob.read(262144):
                checksum.update(chunk)
            if "sha256:" + checksum.hexdigest() != key:
                raise RuntimeFault("corrupt_store", "Artifact digest differs")
            blob.seek(0)
            yield blob

    def save(self, packed):
        if isinstance(packed, dict) and packed.get("profile") == REFERENCE:
            # References cannot bypass validation by being sent through a public
            # import. Internal reuse must explicitly use resolve/capture instead.
            raise RuntimeFault("invalid_input", "A stored reference is not a portable snapshot")
        snapshot = unpack(packed)
        manifest = json.loads(snapshot.manifest)
        entries = manifest.get("files")
        if not isinstance(entries, list):
            raise RuntimeFault("corrupt_store", "Snapshot inventory is missing")
        paths, keys = set(), set()
        for e in entries:
            path, key = e["path"], e["digest"]
            if path in paths or key in keys or path != "artifacts/" + key.removeprefix("sha256:") + ".json":
                raise RuntimeFault("corrupt_store", "Snapshot inventory is not unique and content addressed")
            raw = snapshot.files.get(path)
            if type(raw) is not bytes or len(raw) != e["bytes"] or digest(raw) != key:
                raise RuntimeFault("corrupt_store", "Snapshot inventory differs from its exact artifacts")
            paths.add(path)
            keys.add(key)
            self.put(raw)
        if paths != set(snapshot.files):
            raise RuntimeFault("corrupt_store", "Snapshot contains unlisted artifacts")
        manifest_id = self.put(snapshot.manifest)
        rows = [
            (manifest_id, i, e["digest"], e["role"], e["path"], e["bytes"]) for i, e in enumerate(entries)
        ]
        # The manifest is authoritative. A missing/damaged derived inventory is
        # rebuilt from it, never interpreted as an empty theory.
        self.db.execute("DELETE FROM model_inventories WHERE manifest=?", (manifest_id,))
        self.db.executemany("INSERT INTO model_inventories VALUES(?,?,?,?,?,?)", rows)
        from .views import rebuild

        rebuild(self.db, manifest_id)
        envelope = None
        if packed.get("profile") == "awm-adm-service-snapshot/1":
            envelope = {k: v for k, v in packed.items() if k != "core"}
        return {"profile": REFERENCE, "manifest": manifest_id, "envelope": envelope}

    def resolve(self, reference):
        if not isinstance(reference, dict) or reference.get("profile") != REFERENCE:
            # The old representation is allowed only during supported migration.
            unpack(reference)
            return reference
        if set(reference) != {"profile", "manifest", "envelope"}:
            raise RuntimeFault("corrupt_store", "Invalid stored snapshot reference")
        if isinstance(reference["envelope"], dict) and reference["envelope"].get("profile") == STREAM_CONTEXT:
            raise RuntimeFault(
                "representation_required", "Use the streamed snapshot representation for this revision"
            )
        raw = self.get(reference["manifest"])
        manifest = json.loads(raw)
        files = {}
        for e in manifest["files"]:
            data = self.get(e["digest"])
            if len(data) != e["bytes"] or e["path"] in files:
                raise RuntimeFault("corrupt_store", "Stored snapshot inventory is invalid")
            files[e["path"]] = base64.b64encode(data).decode()
        core = {"manifest": base64.b64encode(raw).decode(), "files": files}
        packed = core if reference["envelope"] is None else reference["envelope"] | {"core": core}
        # Verifies old envelope and temporal-feature correspondence, without
        # accepting source proof reports or changing any artifact bytes.
        unpack(packed)
        return packed

    def snapshot(self, raw, checksum):
        if hashlib.sha256(raw).hexdigest() != checksum:
            raise RuntimeFault("corrupt_store", "Stored revision failed its content digest")
        return self.resolve(loads(raw))


class StoredFiles(SnapshotFiles):
    """Read-only manifest-scoped access; the database handle is service-owned."""

    def __init__(self, repo, manifest):
        self.repo, self.manifest = repo, manifest

    def _entry(self, path):
        row = self.repo.db.execute(
            "SELECT digest,bytes FROM model_inventories WHERE manifest=? AND path=?", (self.manifest, path)
        ).fetchone()
        if row is None:
            raise KeyError(path)
        return row

    def __getitem__(self, path):
        row = self._entry(path)
        raw = self.repo.get(row[0])
        if len(raw) != row[1]:
            raise RuntimeFault("corrupt_store", "Artifact inventory byte count differs")
        return raw

    def __iter__(self):
        for row in self.repo.db.execute(
            "SELECT path FROM model_inventories WHERE manifest=? ORDER BY position", (self.manifest,)
        ):
            yield row[0]

    def __len__(self):
        return self.repo.db.execute(
            "SELECT count(*) FROM model_inventories WHERE manifest=?", (self.manifest,)
        ).fetchone()[0]

    def size(self, path):
        return self._entry(path)[1]

    def open(self, path):
        return self.repo.open_blob(self._entry(path)[0])


def migrate_snapshots(db, checkpoint=None, *, guard=None):
    """Restartable copying; verified references replace old payloads in one cutover.

    Batches commit staged artifacts while every old revision remains authoritative.
    A failure keeps those original payloads; repeating conversion reuses exact bytes.
    This function runs outside any caller transaction under installation ownership.
    """
    extend(db)
    from .registries import capture, resolve

    for kind, table in (("sources", "source_profiles"), ("language", "language_profiles")):
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
            continue
        for generation, raw in db.execute(f"SELECT generation,data FROM {table} ORDER BY generation"):
            if not db.execute(
                "SELECT 1 FROM registry_versions WHERE kind=? AND generation=?", (kind, generation)
            ).fetchone():
                with guard(len(raw)) if guard else nullcontext():
                    db.execute("BEGIN IMMEDIATE")
                    try:
                        capture(db, kind, generation, resolve(db, loads(raw)))
                        db.commit()
                    except BaseException:
                        db.rollback()
                        raise
    for table, identity in (("versions", "root"), ("revisions", "id")):
        for row in db.execute(f"SELECT {identity},payload,digest FROM {table} ORDER BY {identity}"):
            key, raw, checksum = row
            if hashlib.sha256(raw).hexdigest() != checksum:
                raise RuntimeFault("corrupt_store", "Migration found a damaged revision")
            packed = loads(raw)
            if packed.get("profile") == REFERENCE:
                # Existing references receive read-time digest checks, not a
                # repeated full copy or an implicit model re-publication.
                from .views import INDEX_VERSION, rebuild

                status = db.execute(
                    "SELECT version FROM model_index_status WHERE manifest=?", (packed["manifest"],)
                ).fetchone()
                if status is None or status[0] != INDEX_VERSION:
                    size = db.execute(
                        "SELECT coalesce(sum(bytes),0) FROM model_inventories WHERE manifest=?",
                        (packed["manifest"],),
                    ).fetchone()[0]
                    with guard(size) if guard else nullcontext():
                        db.execute("BEGIN IMMEDIATE")
                        try:
                            rebuild(db, packed["manifest"])
                            db.commit()
                        except BaseException:
                            db.rollback()
                            raise
                continue
            with guard(len(raw)) if guard else nullcontext():
                db.execute("BEGIN IMMEDIATE")
                try:
                    repo = ArtifactRepository(db)
                    staged = db.execute(
                        "SELECT original_digest,reference FROM artifact_conversion WHERE kind=? AND identity=?",
                        (table, key),
                    ).fetchone()
                    if staged is not None:
                        if staged[0] != checksum:
                            raise RuntimeFault("corrupt_store", "Revision changed during storage conversion")
                        ref = loads(staged[1])
                    else:
                        ref = repo.save(packed)
                    # Compare the exact canonical packed transport, not only roots.
                    if dumps(repo.resolve(ref)) != raw:
                        raise RuntimeFault("corrupt_store", "Migration changed retained snapshot bytes")
                    db.execute(
                        "INSERT OR REPLACE INTO artifact_conversion VALUES(?,?,?,?)",
                        (table, key, checksum, dumps(ref)),
                    )
                    db.commit()
                except BaseException:
                    db.rollback()
                    raise
            if checkpoint:
                checkpoint(table, key)
    db.execute("BEGIN IMMEDIATE")
    try:
        for table, identity in (("versions", "root"), ("revisions", "id")):
            for row in db.execute(
                "SELECT identity,original_digest,reference FROM artifact_conversion WHERE kind=?", (table,)
            ):
                key, original, raw = row
                result = db.execute(
                    f"UPDATE {table} SET payload=?,digest=? WHERE {identity}=? AND digest=?",
                    (raw, hashlib.sha256(raw).hexdigest(), key, original),
                )
                if result.rowcount != 1:
                    current = db.execute(f"SELECT payload FROM {table} WHERE {identity}=?", (key,)).fetchone()
                    if current is None or current[0] != raw:
                        raise RuntimeFault("corrupt_store", "Migration cutover lost a retained revision")
        db.execute("DELETE FROM artifact_conversion")
        db.execute("PRAGMA user_version=20")
        db.commit()
    except BaseException:
        db.rollback()
        raise
