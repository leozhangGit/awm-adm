"""Immutable payload views and private overlays for receiver-owned large closures."""

import io
from collections.abc import Mapping, MutableMapping
from contextlib import contextmanager


class SnapshotFiles(Mapping):
    """Receiver-owned byte source; not a public filesystem-path descriptor."""

    @contextmanager
    def open(self, path):
        with io.BytesIO(self[path]) as source:
            yield source

    def size(self, path):
        return len(self[path])


class Overlay(MutableMapping):
    """Append/replace private bytes without copying the retained payload set."""

    def __init__(self, base, additions=None):
        self.base, self.additions = base, dict(additions or {})
        self.removed = set()

    def __getitem__(self, key):
        if key in self.removed:
            raise KeyError(key)
        if key in self.additions:
            return self.additions[key]
        return self.base[key]

    def __setitem__(self, key, value):
        if type(value) is not bytes:
            raise TypeError("Artifact values are exact bytes")
        self.removed.discard(key)
        self.additions[key] = value

    def __delitem__(self, key):
        if key not in self:
            raise KeyError(key)
        self.additions.pop(key, None)
        self.removed.add(key)

    def __iter__(self):
        yield from (key for key in self.base if key not in self.removed)
        yield from (key for key in self.additions if key not in self.base and key not in self.removed)

    def __contains__(self, key):
        return key not in self.removed and (key in self.additions or key in self.base)

    def __len__(self):
        return sum(1 for _ in self)

    def size(self, key):
        if key in self.removed:
            raise KeyError(key)
        if key in self.additions:
            return len(self.additions[key])
        return self.base.size(key) if hasattr(self.base, "size") else len(self.base[key])

    def total_bytes(self):
        return sum(self.size(key) for key in self)

    def copy(self):
        result = Overlay(self.base, self.additions)
        result.removed = set(self.removed)
        return result


class Paths(SnapshotFiles):
    """Snapshot paths over a digest-addressed immutable artifact collection."""

    def __init__(self, blobs, inventory):
        self.blobs, self.inventory = blobs, inventory

    def __getitem__(self, path):
        return self.blobs[self.inventory[path]["digest"]]

    def __iter__(self):
        return iter(self.inventory)

    def __len__(self):
        return len(self.inventory)

    def size(self, path):
        return self.inventory[path]["bytes"]

    @contextmanager
    def open(self, path):
        key = self.inventory[path]["digest"]
        if hasattr(self.blobs, "open_blob"):
            with self.blobs.open_blob(key) as stream:
                yield stream
        else:
            with super().open(path) as stream:
                yield stream


def merge(base, additions):
    # Keep ordinary library snapshots/retention behavior unchanged. A service
    # adapter opts into lazy payloads only after validating its owned view.
    if isinstance(base, Overlay) or hasattr(base, "size"):
        return Overlay(base, additions)
    return {**base, **additions}


def copy_blobs(value):
    return (
        value.copy()
        if isinstance(value, Overlay)
        else Overlay(value)
        if hasattr(value, "size")
        else dict(value)
    )
