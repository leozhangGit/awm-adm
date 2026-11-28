"""Uncompressed, digest-ordered portable snapshots with bounded streaming I/O.

Framing verifies bytes and inventory only. Admission still requires the ordinary
snapshot checker; successful decoding never imports proof or publication status.
"""

import hashlib
import io
import json
import os
import struct
import weakref
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from .artifact_views import SnapshotFiles
from .artifacts import digest
from .budget import Budget
from .data import MAX_BYTES, encode, read_json, thaw
from .errors import InvalidIR, ResourceLimit
from .snapshots import ROLES, SnapshotPackage, artifact_path
from .structural import MAX_INVENTORY, MAX_STRUCTURE_BYTES, canonical_chunks, canonical_digest, read_structure

MAGIC = b"ADM-SNAPSHOT-STREAM-1\r\n\x1a\n"
PROFILE = "adm-snapshot-stream/1"
MAX_PAYLOAD = 2_147_483_648
MAX_ARCHIVE = 2_415_919_104
MAX_METADATA = 2_000_000
CHUNK = 262_144
ROLE_IDS = {role: i + 1 for i, role in enumerate(sorted(ROLES))}
ID_ROLES = {v: k for k, v in ROLE_IDS.items()}


class Files(SnapshotFiles):
    """Reader-owned immutable files, addressed only by an authenticated inventory."""

    def __init__(self, root, inventory):
        self.root, self.inventory = Path(root), inventory

    def __iter__(self):
        return iter(self.inventory)

    def __len__(self):
        return len(self.inventory)

    def size(self, path):
        return self.inventory[path]["bytes"]

    @contextmanager
    def open(self, path):
        if path not in self.inventory:
            raise KeyError(path)
        # All paths came from digests. No user path or symlink is followed.
        fd = os.open(self.root / Path(path).name, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as stream:
            yield stream

    def __getitem__(self, path):
        with self.open(path) as stream:
            raw = stream.read(self.inventory[path]["bytes"] + 1)
        row = self.inventory[path]
        if len(raw) != row["bytes"] or digest(raw) != row["digest"]:
            raise InvalidIR("Streamed artifact changed after verification")
        return raw


class StreamPackage(SnapshotPackage):
    def __post_init__(self):
        if not isinstance(self.files, SnapshotFiles):
            raise InvalidIR("A streamed package requires a receiver-owned artifact store")


class ArchiveFiles(SnapshotFiles):
    """Authenticated offsets into one private immutable archive, without extraction."""

    def __init__(self, path, inventory, offsets):
        self.path, self.inventory, self.offsets = Path(path), inventory, offsets
        stat = self.path.stat()
        self.identity = stat.st_dev, stat.st_ino, stat.st_size
        self.fd = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW)
        opened = os.fstat(self.fd)
        if (opened.st_dev, opened.st_ino, opened.st_size) != self.identity:
            os.close(self.fd)
            raise InvalidIR("Private snapshot archive was replaced")
        self._release = weakref.finalize(self, os.close, self.fd)

    def __iter__(self):
        return iter(self.inventory)

    def __len__(self):
        return len(self.inventory)

    def size(self, path):
        return self.inventory[path]["bytes"]

    @contextmanager
    def open(self, path):
        entry = self.inventory[path]
        stat = self.path.lstat()
        if (stat.st_dev, stat.st_ino, stat.st_size) != self.identity:
            raise InvalidIR("Private snapshot archive was replaced")
        # Positioned reads retain one authenticated descriptor, avoiding a file
        # open/seek/close for every leaf. Independent windows never share offsets.
        yield _PositionedWindow(self.fd, self.offsets[path], entry["bytes"])

    def __getitem__(self, path):
        with self.open(path) as source:
            raw = source.read()
        if digest(raw) != self.inventory[path]["digest"]:
            raise InvalidIR("Private archive artifact changed")
        return raw


class _PositionedWindow:
    def __init__(self, fd, offset, remaining):
        self.fd, self.offset, self.remaining = fd, offset, remaining

    def read(self, size=-1):
        count = self.remaining if size < 0 else min(size, self.remaining)
        raw = os.pread(self.fd, count, self.offset)
        self.offset += len(raw)
        self.remaining -= len(raw)
        return raw


def _metadata(manifest, features):
    rows = manifest["files"]
    value = {
        "profile": PROFILE,
        "manifest": {k: v for k, v in manifest.items() if k != "files"},
        "manifest_digest": canonical_digest(manifest),
        "required_features": features,
        "artifact_count": len(rows),
        "payload_bytes": 0,
    }
    content = sum(e["bytes"] for e in rows)
    # The decimal payload field is included in its own canonical byte count.
    for _ in range(10):
        raw = encode(value)
        size = len(raw) + content
        if value["payload_bytes"] == size:
            return raw
        value["payload_bytes"] = size
    raise InvalidIR("Cannot encode snapshot payload count")


def write(package, output, *, features=(), budget=None, payload_limit=MAX_PAYLOAD, archive_limit=MAX_ARCHIVE):
    budget = budget or Budget(100_000_000, 900)
    if list(features) not in ([], ["temporal-evidence/1"]):
        raise InvalidIR("Unsupported required snapshot features")
    manifest = read_structure(package.manifest, "snapshot_manifest")
    rows = manifest["files"]
    if not 1 <= len(rows) <= MAX_INVENTORY:
        raise ResourceLimit("Streamed snapshot artifact count exceeds limit")
    if rows != sorted(rows, key=lambda e: e["digest"]):
        raise InvalidIR("Stream export requires a canonical digest-ordered inventory")
    metadata = _metadata(manifest, list(features))
    if len(metadata) > MAX_METADATA:
        raise ResourceLimit("Stream metadata exceeds leaf bound")
    if json.loads(metadata)["payload_bytes"] > payload_limit:
        raise ResourceLimit("Streamed snapshot payload exceeds limit")
    hasher, size = hashlib.sha256(), 0

    def emit(raw):
        nonlocal size
        budget.tick()
        size += len(raw)
        if size + 32 > archive_limit:
            raise ResourceLimit("Streamed snapshot archive exceeds limit")
        hasher.update(raw)
        output.write(raw)

    emit(MAGIC)
    emit(struct.pack(">Q", len(metadata)))
    emit(metadata)
    previous, paths = "", set()
    for e in rows:
        key, role, length = e["digest"], e["role"], e["bytes"]
        if key <= previous or e["path"] != artifact_path(key) or role not in ROLE_IDS:
            raise InvalidIR("Invalid stream inventory order, path or role")
        maximum = MAX_STRUCTURE_BYTES if role in {"theory", "provenance"} else MAX_BYTES
        if type(length) is not int or not 0 < length <= maximum:
            raise ResourceLimit("Artifact exceeds its role byte limit")
        emit(bytes([ROLE_IDS[role]]) + bytes.fromhex(key.removeprefix("sha256:")) + struct.pack(">Q", length))
        actual, leaf = 0, hashlib.sha256()
        if isinstance(package.files, SnapshotFiles):
            context = package.files.open(e["path"])
        else:
            context = io.BytesIO(package.files[e["path"]])
        with context as stream:
            while raw := stream.read(CHUNK):
                actual += len(raw)
                if actual > length:
                    raise InvalidIR("Artifact exceeds declared size")
                leaf.update(raw)
                emit(raw)
        if actual != length or "sha256:" + leaf.hexdigest() != key:
            raise InvalidIR("Stream artifact size or digest mismatch")
        paths.add(e["path"])
        previous = key
    if paths != set(package.files):
        raise InvalidIR("Snapshot contains unlisted artifacts")
    output.write(hasher.digest())
    return {
        "profile": PROFILE,
        "bytes": size + 32,
        "digest": "sha256:" + hasher.hexdigest(),
        "artifacts": len(rows),
    }


@contextmanager
def read(
    stream,
    *,
    staging_parent,
    budget=None,
    payload_limit=MAX_PAYLOAD,
    archive_limit=MAX_ARCHIVE,
    _owned_archive=None,
):
    """Hold private staged bytes through full validation; never activate a model."""
    budget = budget or Budget(100_000_000, 900)
    hasher, size = hashlib.sha256(), 0

    def take(count, *, hashed=True):
        nonlocal size
        output = bytearray()
        while len(output) < count:
            budget.tick()
            raw = stream.read(min(CHUNK, count - len(output)))
            if not raw:
                raise InvalidIR("Truncated snapshot stream")
            size += len(raw)
            if size > archive_limit:
                raise ResourceLimit("Streamed snapshot archive exceeds limit")
            if hashed:
                hasher.update(raw)
            output.extend(raw)
        return bytes(output)

    if take(len(MAGIC)) != MAGIC:
        raise InvalidIR("Unsupported snapshot stream magic")
    length = struct.unpack(">Q", take(8))[0]
    if not 1 <= length <= MAX_METADATA:
        raise ResourceLimit("Stream metadata exceeds bound")
    raw = take(length)
    metadata = thaw(read_json(raw))
    if encode(metadata) != raw or set(metadata) != {
        "profile",
        "manifest",
        "manifest_digest",
        "required_features",
        "artifact_count",
        "payload_bytes",
    }:
        raise InvalidIR("Noncanonical or unsupported stream metadata")
    if metadata["profile"] != PROFILE or metadata["required_features"] not in ([], ["temporal-evidence/1"]):
        raise InvalidIR("Unsupported required snapshot features")
    count, payload = metadata["artifact_count"], metadata["payload_bytes"]
    if type(count) is not int or not 1 <= count <= MAX_INVENTORY:
        raise ResourceLimit("Streamed snapshot artifact count exceeds limit")
    if type(payload) is not int or not length <= payload <= payload_limit:
        raise ResourceLimit("Streamed snapshot payload exceeds limit")
    manifest = metadata["manifest"]
    if not isinstance(manifest, dict) or "files" in manifest:
        raise InvalidIR("Invalid streamed manifest metadata")
    with TemporaryDirectory(prefix=".snapshot-stage-", dir=staging_parent) as folder:
        os.chmod(folder, 0o700)
        inventory, offsets, actual, previous = {}, {}, length, ""
        features = set()
        for _ in range(count):
            frame = take(41)
            role = ID_ROLES.get(frame[0])
            key = "sha256:" + frame[1:33].hex()
            length = struct.unpack(">Q", frame[33:])[0]
            if role is None or key <= previous:
                raise InvalidIR("Stream frames have an unknown role or nonunique order")
            maximum = MAX_STRUCTURE_BYTES if role in {"theory", "provenance"} else MAX_BYTES
            if not 0 < length <= maximum or actual + length > payload:
                raise ResourceLimit("Stream artifact exceeds its role or payload allowance")
            path = artifact_path(key)
            offsets[path] = size
            leaf, left = hashlib.sha256(), length
            from contextlib import nullcontext

            with (
                (Path(folder) / Path(path).name).open("xb") if _owned_archive is None else nullcontext(None)
            ) as target:
                if target is not None:
                    os.chmod(target.name, 0o400)
                evidence = bytearray() if role == "evidence" else None
                while left:
                    chunk = take(min(CHUNK, left))
                    if target is not None:
                        target.write(chunk)
                    if evidence is not None:
                        evidence.extend(chunk)
                    leaf.update(chunk)
                    left -= len(chunk)
            if "sha256:" + leaf.hexdigest() != key:
                raise InvalidIR("Stream artifact digest mismatch")
            inventory[path] = {"path": path, "digest": key, "bytes": length, "role": role}
            actual += length
            previous = key
            if role == "evidence":
                # Feature discovery cannot be hidden by stripping an envelope.
                item = thaw(read_json(bytes(evidence)))
                content = item.get("content") if isinstance(item, dict) else None
                if isinstance(content, dict) and str(content.get("profile", "")).startswith(
                    "awm-adm-temporal-binding/"
                ):
                    if content["profile"] != "awm-adm-temporal-binding/1":
                        raise InvalidIR("Unsupported temporal feature")
                    features.add("temporal-evidence/1")
        checksum = hasher.digest()
        if take(32, hashed=False) != checksum or stream.read(1):
            raise InvalidIR("Snapshot checksum mismatch or trailing bytes")
        if actual != payload or sorted(features) != metadata["required_features"]:
            raise InvalidIR("Snapshot payload or required features mismatch")
        manifest = {**manifest, "files": list(inventory.values())}
        encoded_manifest = io.BytesIO()
        for chunk in canonical_chunks(manifest):
            encoded_manifest.write(chunk)
            if encoded_manifest.tell() > MAX_STRUCTURE_BYTES:
                raise ResourceLimit("Reconstructed manifest exceeds structural byte bound")
        manifest_bytes = encoded_manifest.getvalue()
        if digest(manifest_bytes) != metadata["manifest_digest"]:
            raise InvalidIR("Reconstructed manifest digest differs")
        files = (
            Files(folder, inventory)
            if _owned_archive is None
            else ArchiveFiles(_owned_archive, inventory, offsets)
        )
        yield StreamPackage(manifest_bytes, files), metadata


def open_archive(path, *, budget=None, payload_limit=MAX_PAYLOAD, archive_limit=MAX_ARCHIVE):
    """Index a receiver-owned archive; callers own its lifetime and write fencing.

    This is not a public path API. It checks every frame/digest/feature before
    returning offsets. Semantic admission remains a separate mandatory step.
    """
    path = Path(path)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with (
        os.fdopen(fd, "rb") as source,
        read(
            source,
            staging_parent=path.parent,
            budget=budget,
            payload_limit=payload_limit,
            archive_limit=archive_limit,
            _owned_archive=path,
        ) as result,
    ):
        return result
