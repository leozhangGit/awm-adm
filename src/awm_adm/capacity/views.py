"""Revision-pinned bounded artifact/declaration access without snapshot packing."""

import base64
import json
from collections import OrderedDict
from collections.abc import Mapping

from ..engine.artifacts import digest
from ..engine.data import read_json, thaw
from ..engine.structural import read_structure
from ..runtime.protocol import RuntimeFault, dumps
from .artifacts import REFERENCE, ArtifactRepository

INDEX_VERSION = 5
PAGE_BYTES = 524_288


def extend(db):
    db.execute(
        "CREATE TABLE IF NOT EXISTS model_fact_symbols (manifest TEXT NOT NULL,symbol TEXT NOT NULL,PRIMARY KEY(manifest,symbol))"
    )
    db.execute(
        "CREATE TABLE IF NOT EXISTS model_search_payloads (digest TEXT PRIMARY KEY,body BLOB NOT NULL)"
    )
    db.execute("""CREATE TABLE IF NOT EXISTS model_search (
        manifest TEXT NOT NULL,digest TEXT NOT NULL,category TEXT NOT NULL,
        kind TEXT NOT NULL,name TEXT NOT NULL,search_text TEXT NOT NULL,body BLOB NOT NULL,
        PRIMARY KEY(manifest,digest))""")
    db.execute("CREATE INDEX IF NOT EXISTS model_search_order ON model_search(manifest,category,name,digest)")
    db.execute("""CREATE TABLE IF NOT EXISTS model_manifest_meta (
        manifest TEXT PRIMARY KEY,body BLOB NOT NULL,digest TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS model_symbols (
        manifest TEXT NOT NULL, symbol TEXT NOT NULL, digest TEXT NOT NULL,
        origin TEXT NOT NULL, PRIMARY KEY(manifest,symbol))""")
    db.execute("""CREATE TABLE IF NOT EXISTS model_dependencies (
        manifest TEXT NOT NULL,symbol TEXT NOT NULL,dependency TEXT NOT NULL,digest TEXT NOT NULL,
        PRIMARY KEY(manifest,symbol,dependency))""")
    db.execute(
        "CREATE INDEX IF NOT EXISTS model_dependents ON model_dependencies(manifest,dependency,symbol)"
    )
    db.execute("""CREATE TABLE IF NOT EXISTS model_index_status (
        manifest TEXT PRIMARY KEY,version INTEGER NOT NULL,declarations INTEGER NOT NULL,
        artifacts INTEGER NOT NULL)""")


def rebuild(db, manifest_id):
    for _ in rebuild_steps(db, manifest_id):
        pass


def rebuild_context(db, manifest_id):
    """Read immutable structural inputs before acquiring the publication fence."""
    repo = ArtifactRepository(db)
    manifest = json.loads(repo.get(manifest_id))
    theory = read_structure(repo.get(manifest["theory_root"]), "theory")
    support = read_structure(repo.get(manifest["provenance_root"]), "snapshot_provenance")["declarations"]
    index = theory["declarations"]
    if set(index) != set(support):
        raise RuntimeFault("corrupt_store", "Declaration/support index differs")
    return manifest, index, support


def rebuild_steps(db, manifest_id, *, prepared=None):
    """Yield between bounded index units; status is installed only at the end."""
    repo = ArtifactRepository(db)
    manifest, index, support = prepared or rebuild_context(db, manifest_id)
    db.execute("DELETE FROM model_symbols WHERE manifest=?", (manifest_id,))
    db.execute("DELETE FROM model_dependencies WHERE manifest=?", (manifest_id,))
    db.execute("DELETE FROM model_fact_symbols WHERE manifest=?", (manifest_id,))
    for symbol, key in sorted(index.items()):
        leaf = thaw(read_json(repo.get(key)))
        origin = thaw(read_json(repo.get(support[symbol])))
        if leaf.get("symbol") != symbol or origin.get("declaration") != key:
            raise RuntimeFault("corrupt_store", "Declaration index does not match exact artifacts")
        db.execute("INSERT INTO model_symbols VALUES(?,?,?,?)", (manifest_id, symbol, key, support[symbol]))
        db.executemany(
            "INSERT INTO model_dependencies VALUES(?,?,?,?)",
            ((manifest_id, symbol, s, k) for s, k in sorted(leaf["dependencies"].items())),
        )
        yield
    from ..interaction.knowledge import record

    documents = Documents(repo, manifest_id)
    db.execute("DELETE FROM model_search WHERE manifest=?", (manifest_id,))
    for entry in manifest["files"]:
        if entry["role"] not in {"declaration", "evidence"}:
            continue
        value = documents[entry["digest"]]
        origin = documents[support[value["symbol"]]] if entry["role"] == "declaration" else None
        row = record(entry, documents, origin)
        if origin and any(is_fact_binding(documents[eid]) for eid in origin["evidence"]):
            db.execute("INSERT INTO model_fact_symbols VALUES(?,?)", (manifest_id, value["symbol"]))
        searchable = " ".join(
            row.get(k, "") for k in ("name", "label", "kind", "description", "excerpt")
        ).casefold()
        if row.get("capability"):
            searchable += " " + " ".join(d["purpose"] for d in row["capability"]["descriptions"]).casefold()
        raw = dumps(row)
        payload_id = digest(raw)
        db.execute("INSERT OR IGNORE INTO model_search_payloads VALUES(?,?)", (payload_id, raw))
        db.execute(
            "INSERT INTO model_search VALUES(?,?,?,?,?,?,?)",
            (manifest_id, row["id"], row["category"], row["kind"], row["name"], searchable, payload_id),
        )
        yield
    db.execute(
        "INSERT OR REPLACE INTO model_index_status VALUES(?,?,?,?)",
        (manifest_id, INDEX_VERSION, len(index), len(manifest["files"])),
    )
    metadata = dumps({k: v for k, v in manifest.items() if k != "files"})
    db.execute(
        "INSERT OR REPLACE INTO model_manifest_meta VALUES(?,?,?)", (manifest_id, metadata, digest(metadata))
    )


def is_fact_binding(value):
    content = value.get("content")
    return isinstance(content, dict) and content.get("profile") in {
        "awm-adm-projected-fact/1",
        "awm-adm-temporal-binding/1",
    }


class Documents(Mapping):
    """Small LRU over exact leaves; iteration does not load all payloads."""

    def __init__(self, repo, manifest):
        self.repo, self.manifest = repo, manifest
        self.cache = OrderedDict()
        self.size = 0

    def __getitem__(self, key):
        if key is None:
            raise KeyError(key)
        if key in self.cache:
            self.cache.move_to_end(key)
            return self.cache[key][0]
        if not self.repo.db.execute(
            "SELECT 1 FROM model_inventories WHERE manifest=? AND digest=?", (self.manifest, key)
        ).fetchone():
            raise KeyError(key)
        raw = self.repo.get(key)
        value = thaw(read_json(raw))
        self.cache[key] = (value, len(raw))
        self.size += len(raw)
        while self.size > 4_194_304 and len(self.cache) > 1:
            _, (_, size) = self.cache.popitem(last=False)
            self.size -= size
        return value

    def __iter__(self):
        for row in self.repo.db.execute(
            "SELECT digest FROM model_inventories WHERE manifest=? ORDER BY position", (self.manifest,)
        ):
            yield row[0]

    def __len__(self):
        return self.repo.db.execute(
            "SELECT count(*) FROM model_inventories WHERE manifest=?", (self.manifest,)
        ).fetchone()[0]


class ArtifactView:
    def __init__(self, db, model, revision, context, reference):
        if not isinstance(reference, dict) or reference.get("profile") != REFERENCE:
            raise RuntimeFault("not_ready", "Artifact indexes are pending storage conversion")
        self.db, self.model, self.revision, self.context = db, model, revision, context
        self.manifest = reference["manifest"]
        self.features = tuple((reference.get("envelope") or {}).get("required_features", []))
        self.repo = ArtifactRepository(db)
        meta = db.execute(
            "SELECT body,digest FROM model_manifest_meta WHERE manifest=?", (self.manifest,)
        ).fetchone()
        if meta is None or digest(meta["body"]) != meta["digest"]:
            raise RuntimeFault("index_pending", "Model metadata index needs checked reconstruction")
        self.metadata = json.loads(meta["body"])
        self.documents = Documents(self.repo, self.manifest)
        status = db.execute("SELECT * FROM model_index_status WHERE manifest=?", (self.manifest,)).fetchone()
        if status is None or status["version"] != INDEX_VERSION:
            raise RuntimeFault("index_pending", "Accepted model index requires checked reconstruction")
        count = db.execute(
            "SELECT count(*) FROM model_symbols WHERE manifest=?", (self.manifest,)
        ).fetchone()[0]
        artifacts = db.execute(
            "SELECT count(*) FROM model_inventories WHERE manifest=?", (self.manifest,)
        ).fetchone()[0]
        if count != status["declarations"] or artifacts != status["artifacts"]:
            raise RuntimeFault("index_pending", "Accepted model index is incomplete; knowledge is not empty")
        expected_search = db.execute(
            "SELECT count(*) FROM model_inventories WHERE manifest=? AND role IN ('declaration','evidence')",
            (self.manifest,),
        ).fetchone()[0]
        if (
            db.execute("SELECT count(*) FROM model_search WHERE manifest=?", (self.manifest,)).fetchone()[0]
            != expected_search
        ):
            raise RuntimeFault("index_pending", "Accepted knowledge search index is incomplete")

    def declaration(self, symbol):
        row = self.db.execute(
            "SELECT digest,origin FROM model_symbols WHERE manifest=? AND symbol=?", (self.manifest, symbol)
        ).fetchone()
        if row is None:
            raise RuntimeFault("not_found", "No accepted declaration has that exact symbol")
        leaf = self.documents[row["digest"]]
        if leaf.get("symbol") != symbol:
            raise RuntimeFault("corrupt_store", "Declaration index is inconsistent")
        return {
            "symbol": symbol,
            "digest": row["digest"],
            "origin": row["origin"],
            "declaration": leaf["declaration"],
            "dependencies": leaf["dependencies"],
        }

    def dependencies(self, symbol, *, reverse=False):
        column = "dependency" if reverse else "symbol"
        output = "symbol" if reverse else "dependency"
        return [
            r[0]
            for r in self.db.execute(
                f"SELECT {output} FROM model_dependencies WHERE manifest=? AND {column}=? ORDER BY {output}",
                (self.manifest, symbol),
            )
        ]

    def page(self, *, role=None, cursor=None, limit=100, byte_limit=PAGE_BYTES):
        if type(limit) is not int or not 1 <= limit <= 100 or not 1024 <= byte_limit <= PAGE_BYTES:
            raise RuntimeFault("invalid_input", "Invalid artifact page bounds")
        allowed = {"theory", "declaration", "evidence", "state", "provenance", "admission", "conformance"}
        if role is not None and role not in allowed:
            raise RuntimeFault("invalid_input", "Unknown artifact collection")
        offset = -1
        binding = {"model": self.model, "revision": self.revision, "manifest": self.manifest, "role": role}
        if cursor:
            try:
                if not isinstance(cursor, str) or len(cursor) > 2048:
                    raise ValueError
                decoded = json.loads(base64.urlsafe_b64decode(cursor))
                if (
                    set(decoded) != {"binding", "after"}
                    or decoded["binding"] != binding
                    or type(decoded["after"]) is not int
                    or decoded["after"] < 0
                ):
                    raise ValueError
                offset = decoded["after"]
            except (ValueError, TypeError):
                raise RuntimeFault("stale_cursor", "Cursor does not match this pinned collection") from None
        where = "manifest=? AND (? IS NULL OR role=?)"
        total = self.db.execute(
            f"SELECT count(*) FROM model_inventories WHERE {where}", (self.manifest, role, role)
        ).fetchone()[0]
        rows = self.db.execute(
            f"SELECT position,digest,role,bytes FROM model_inventories WHERE {where} AND position>? ORDER BY position LIMIT ?",
            (self.manifest, role, role, offset, limit + 1),
        ).fetchall()
        items, size = [], 0
        for row in rows[:limit]:
            value = {"digest": row["digest"], "role": row["role"], "bytes": row["bytes"]}
            if row["bytes"] > byte_limit // 2:
                value["detail_required"] = True
            else:
                raw = self.repo.get(row["digest"])
                value["document"] = json.loads(raw)
            charge = len(dumps(value))
            if items and size + charge > byte_limit:
                break
            if size + charge > byte_limit:
                value = {
                    "digest": row["digest"],
                    "role": row["role"],
                    "bytes": row["bytes"],
                    "detail_required": True,
                }
                charge = len(dumps(value))
            items.append(value)
            size += charge
            offset = row["position"]
        more = len(rows) > len(items)
        next_cursor = (
            base64.urlsafe_b64encode(dumps({"binding": binding, "after": offset})).decode() if more else None
        )
        return {
            "revision_id": self.revision,
            "context": self.context,
            "collection": role,
            "total": total,
            "items": items,
            "next_cursor": next_cursor,
            "complete": not more,
        }
