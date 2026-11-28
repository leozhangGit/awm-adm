"""Known aggregate documents with bounded leaves and unchanged canonical encoding.

These entry points are selected by the receiving reader's artifact role. An
arbitrary evidence record cannot request a larger syntax budget.
"""

import hashlib
import io
import json
from collections.abc import Mapping
from types import MappingProxyType

from .data import MAX_BYTES, encode, name, read_json, shape, thaw
from .errors import InvalidIR, ResourceLimit

MAX_ENTRIES = 65_536
MAX_INVENTORY = 524_288
MAX_STRUCTURE_BYTES = 134_217_728


def canonical_chunks(value):
    """Exactly encode(), including ASCII escaping, sorted keys and final newline."""

    def visit(item):
        if isinstance(item, Mapping):
            yield b"{"
            for i, key in enumerate(sorted(item)):
                if not isinstance(key, str):
                    raise InvalidIR("Object keys must be strings")
                if i:
                    yield b","
                yield json.dumps(key, ensure_ascii=True, allow_nan=False).encode()
                yield b":"
                yield from visit(item[key])
            yield b"}"
        elif isinstance(item, (list, tuple)):
            yield b"["
            for i, child in enumerate(item):
                if i:
                    yield b","
                yield from visit(child)
            yield b"]"
        else:
            yield json.dumps(item, ensure_ascii=True, allow_nan=False, separators=(",", ":")).encode()

    yield from visit(value)
    yield b"\n"


def canonical_digest(value):
    hasher = hashlib.sha256()
    for chunk in canonical_chunks(value):
        hasher.update(chunk)
    return "sha256:" + hasher.hexdigest()


class _Tokens:
    def __init__(self, stream, maximum):
        self.stream, self.maximum = stream, maximum
        self.buffer, self.total, self.eof = "", 0, False
        self.decoder = json.JSONDecoder(object_pairs_hook=self.pairs, parse_constant=self.constant)

    @staticmethod
    def pairs(items):
        result = {}
        for k, v in items:
            if k in result:
                raise InvalidIR("Duplicate JSON key", key=k)
            result[k] = v
        return result

    @staticmethod
    def constant(_):
        raise InvalidIR("Non-JSON numeric constant")

    def more(self):
        raw = self.stream.read(65536)
        if not raw:
            self.eof = True
            return
        self.total += len(raw)
        if self.total > self.maximum:
            raise ResourceLimit("Structural document exceeds byte limit")
        # Canonical artifacts use ASCII escaping; arbitrary UTF-8 is not a
        # second representation of a structural artifact with the same digest.
        try:
            self.buffer += raw.decode("ascii")
        except UnicodeError as error:
            raise InvalidIR("Structural artifacts require canonical ASCII escaping") from error

    def whitespace(self):
        while True:
            self.buffer = self.buffer.lstrip()
            if self.buffer or self.eof:
                return
            self.more()

    def peek(self):
        self.whitespace()
        return self.buffer[:1]

    def eat(self, char):
        if self.peek() != char:
            raise InvalidIR("Malformed structural JSON framing")
        self.buffer = self.buffer[1:]

    def value(self):
        self.whitespace()
        while True:
            try:
                item, end = self.decoder.raw_decode(self.buffer)
                # A numeric token at the end of a chunk may not be complete.
                if end == len(self.buffer) and not self.eof:
                    self.more()
                    continue
                if end > MAX_BYTES:
                    raise ResourceLimit("Structural entry exceeds leaf byte limit")
                self.buffer = self.buffer[end:]
                return thaw(read_json(item, encoded=False))
            except json.JSONDecodeError as error:
                if self.eof:
                    raise InvalidIR("Truncated structural JSON") from error
                if len(self.buffer) > MAX_BYTES:
                    raise ResourceLimit("Structural entry exceeds leaf byte limit") from error
                self.more()

    def mapping(self, maximum, field_reader=None):
        self.eat("{")
        result = {}
        last = None
        if self.peek() == "}":
            self.eat("}")
            return result
        while True:
            key = self.value()
            if not isinstance(key, str) or (last is not None and key <= last):
                raise InvalidIR("Structural keys must be unique and canonically sorted")
            if len(result) >= maximum:
                raise ResourceLimit("Structural index exceeds entry limit")
            self.eat(":")
            result[key] = field_reader(key) if field_reader else self.value()
            last = key
            if self.peek() == "}":
                self.eat("}")
                return result
            self.eat(",")

    def array(self, maximum):
        self.eat("[")
        result = []
        if self.peek() == "]":
            self.eat("]")
            return result
        while True:
            if len(result) >= maximum:
                raise ResourceLimit("Structural inventory exceeds entry limit")
            result.append(self.value())
            if self.peek() == "]":
                self.eat("]")
                return result
            self.eat(",")


def read_structure(source, role):
    if role not in {"theory", "snapshot_provenance", "snapshot_manifest", "candidate"}:
        raise InvalidIR("Unknown structural artifact role")
    stream = io.BytesIO(source) if isinstance(source, bytes) else source
    tokens = _Tokens(stream, MAX_STRUCTURE_BYTES)

    def field(key):
        if key == "declarations" and role in {"theory", "snapshot_provenance"}:
            return tokens.mapping(MAX_ENTRIES)
        if key == "files" and role == "snapshot_manifest":
            return tokens.array(MAX_INVENTORY)
        if role == "candidate" and key in {"proposals", "retractions", "attachments"}:
            return tokens.array(MAX_INVENTORY if key == "attachments" else MAX_ENTRIES)
        return tokens.value()

    value = tokens.mapping(32, field)
    if tokens.peek():
        raise InvalidIR("Trailing structural content")
    if role == "theory":
        shape(value, ("profile", "checker", "declarations"))
    elif role == "snapshot_provenance":
        shape(value, ("artifact_kind", "theory_version", "declarations", "lineage"))
        if value["artifact_kind"] != "snapshot_provenance":
            raise InvalidIR("Wrong structural provenance kind")
    # The snapshot reader checks the manifest profile and fields independently.
    return value


def model_document(source, budget):
    """A model is a collection of independently bounded semantic declarations."""
    if not isinstance(source, Mapping):
        return read_json(source)  # Existing bounded complete-document adapter.
    shape(source, ("profile", "declarations"))
    declarations = source["declarations"]
    if not isinstance(declarations, Mapping):
        raise InvalidIR("declarations must be an object")
    if len(declarations) > MAX_ENTRIES:
        raise ResourceLimit("Accepted declaration capacity exceeded")
    checked = {}
    size = 0
    for symbol, item in declarations.items():
        budget.tick()
        name(symbol, qualified=True)
        leaf = read_json(item, encoded=False)
        size += len(encode(symbol)) + len(encode(leaf))
        if size > 2_147_483_648:
            raise ResourceLimit("Model declaration bytes exceed capacity")
        checked[symbol] = leaf
    return MappingProxyType({"profile": source["profile"], "declarations": MappingProxyType(checked)})
