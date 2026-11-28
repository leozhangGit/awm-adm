"""Captured growth policy and explicit structural/read ceilings.

Large-profile activation is a build gate, never an operator bypass of verification.
"""

from hashlib import sha256
from typing import Literal

from pydantic import Field, model_validator

from ..contracts import ClosedModel
from ..runtime.protocol import RuntimeFault, dumps

REGISTRY_ENTRIES = 65_536
ARTIFACTS = 524_288
SNAPSHOT_PAYLOAD_BYTES = 2_147_483_648
SNAPSHOT_ARCHIVE_BYTES = 2_415_919_104
MAINTENANCE_WORK = 100_000_000
MAINTENANCE_SECONDS = 900
LARGE_PROFILE_VERIFIED = True
SMALL_BOUNDS = {
    "entities": 128,
    "scopes": 256,
    "facts": 4096,
    "language_entries": 128,
    "source_identities": 100,
    "artifacts": 4096,
    "snapshot_payload_bytes": 32_000_000,
    "snapshot_archive_bytes": 34_000_000,
}


class CapacityPolicy(ClosedModel):
    profile: Literal["adm-capacity-policy/1"] = "adm-capacity-policy/1"
    predicates: int = Field(default=REGISTRY_ENTRIES, ge=1, le=REGISTRY_ENTRIES, strict=True)
    entities: int = Field(default=REGISTRY_ENTRIES, ge=1, le=REGISTRY_ENTRIES, strict=True)
    scopes: int = Field(default=REGISTRY_ENTRIES, ge=1, le=REGISTRY_ENTRIES, strict=True)
    declarations: int = Field(default=REGISTRY_ENTRIES, ge=1, le=REGISTRY_ENTRIES, strict=True)
    facts: int = Field(default=REGISTRY_ENTRIES, ge=1, le=REGISTRY_ENTRIES, strict=True)
    language_entries: int = Field(default=REGISTRY_ENTRIES, ge=1, le=REGISTRY_ENTRIES, strict=True)
    source_identities: int = Field(default=REGISTRY_ENTRIES, ge=1, le=REGISTRY_ENTRIES, strict=True)
    active_work_items: int = Field(default=1000, ge=1, le=100_000, strict=True)
    active_work_bytes: int = Field(default=67_108_864, ge=1024, le=1_073_741_824, strict=True)
    artifacts: int = Field(default=ARTIFACTS, ge=1, le=ARTIFACTS, strict=True)
    snapshot_payload_bytes: int = Field(
        default=SNAPSHOT_PAYLOAD_BYTES, ge=1024, le=SNAPSHOT_PAYLOAD_BYTES, strict=True
    )
    snapshot_archive_bytes: int = Field(
        default=SNAPSHOT_ARCHIVE_BYTES, ge=1024, le=SNAPSHOT_ARCHIVE_BYTES, strict=True
    )
    model_storage_bytes: int = Field(default=17_179_869_184, ge=1_048_576, le=107_374_182_400, strict=True)
    installation_storage_bytes: int = Field(
        default=68_719_476_736, ge=1_048_576, le=1_099_511_627_776, strict=True
    )

    @model_validator(mode="after")
    def hierarchy(self):
        if self.facts > self.declarations:
            raise ValueError("Temporal facts count within the total declaration capacity")
        if self.model_storage_bytes > self.installation_storage_bytes:
            raise ValueError("Model storage cannot exceed installation storage")
        if self.snapshot_payload_bytes > self.snapshot_archive_bytes:
            raise ValueError("Snapshot payload cannot exceed its container allowance")
        return self

    def require_supported(self):
        # Existing configured storage bounds and predicates remain supported. This
        # gate prevents new registry/transfer settings from outrunning their paths.
        if not LARGE_PROFILE_VERIFIED:
            for field, cap in SMALL_BOUNDS.items():
                if getattr(self, field) > cap:
                    raise CapacityViolation(
                        field,
                        "configuration",
                        getattr(self, field),
                        cap,
                        policy_revision=self.identity,
                        layer="verified_profile",
                    )
        return self

    @classmethod
    def supported_bounds(cls):
        return {
            name: {
                "minimum": schema["minimum"],
                "maximum": schema["maximum"]
                if LARGE_PROFILE_VERIFIED
                else SMALL_BOUNDS.get(name, schema["maximum"]),
                "unit": "bytes" if name.endswith("bytes") else "items",
            }
            for name, schema in cls.model_json_schema()["properties"].items()
            if "minimum" in schema
        }

    @property
    def identity(self):
        return "sha256:" + sha256(dumps(self.model_dump())).hexdigest()

    def captured(self):
        return {"identity": self.identity, "values": self.model_dump()}

    @property
    def gateway_allocation(self):
        # The gateway has a separate volume. Reserve a partition instead of
        # pretending a stale remote disk measurement is an atomic global quota.
        return max(65_536, self.installation_storage_bytes // 16)

    @classmethod
    def restore(cls, record):
        if not isinstance(record, dict) or set(record) != {"identity", "values"}:
            raise RuntimeFault("corrupt_store", "Invalid captured capacity policy")
        policy = cls.model_validate(record["values"])
        if policy.identity != record["identity"]:
            raise RuntimeFault("corrupt_store", "Captured capacity policy digest differs")
        return policy


class CapacityViolation(RuntimeFault):
    def __init__(
        self,
        resource,
        scope,
        required,
        limit,
        *,
        current=None,
        shared=None,
        reused=None,
        policy_revision=None,
        layer="capacity_policy",
        provider_call_dispatched=None,
        publication_state="unchanged",
    ):
        super().__init__(
            "capacity_exceeded",
            f"{resource.replace('_', ' ').capitalize()} needs {required}; "
            f"the {scope} limit is {limit}. Accepted knowledge is unchanged.",
        )
        self.diagnostic = {
            "code": self.code,
            "resource": resource,
            "scope": scope,
            "units": "bytes" if resource.endswith("bytes") else "items",
            "required": required,
            "limit": limit,
            "current": current,
            "available": None if current is None else max(0, limit - current),
            "shared": shared,
            "reused": reused,
            "policy_revision": policy_revision,
            "limiting_layer": layer,
            "provider_call_dispatched": provider_call_dispatched,
            "publication_state": publication_state,
            "message": str(self),
        }


def check_growth(resource, existing, proposed, limit, *, policy_revision=None):
    """Count the resulting active registry, not the union of retired history.

    Existing over-bound content may stay the same size or shrink. Any net growth
    must fit the current bound; retained physical history is charged separately.
    """
    old, new = set(existing), set(proposed)
    if len(new) > max(limit, len(old)):
        raise CapacityViolation(
            resource,
            "model_growth",
            len(new),
            limit,
            current=len(old),
            shared=len(old & new),
            policy_revision=policy_revision,
        )


def snapshot_sizes(header, content_bytes, count, features):
    """Exact canonical stream sizes from indexed counts, without whole inventories."""
    from ..engine.data import encode
    from ..engine.streams import MAGIC, PROFILE

    metadata = {
        "profile": PROFILE,
        "manifest": header,
        "manifest_digest": "sha256:" + "0" * 64,
        "required_features": list(features),
        "artifact_count": count,
        "payload_bytes": 0,
    }
    for _ in range(10):
        size = content_bytes + len(encode(metadata))
        if size == metadata["payload_bytes"]:
            return size, size + len(MAGIC) + 8 + 41 * count + 32
        metadata["payload_bytes"] = size
    raise RuntimeFault("corrupt_store", "Snapshot size did not stabilize")
