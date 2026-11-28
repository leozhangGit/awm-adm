"""Owned upgrade staging with disk headroom and durable bounded phase accounting."""

import hashlib
import time
from contextlib import contextmanager
from uuid import uuid4

from ..runtime.protocol import RuntimeFault, dumps
from .artifacts import migrate_snapshots
from .maintenance import Maintenance
from .policy import MAINTENANCE_SECONDS, CapacityPolicy
from .reservations import Reservations


def migrate_owned(store, model, db):
    policy = getattr(store, "capacity_policy", None) or CapacityPolicy(
        model_storage_bytes=store.limits.instance_storage_bytes,
        installation_storage_bytes=store.limits.installation_storage_bytes,
    )
    # Original references remain authoritative until the final cutover. Their
    # digests give repeated startup attempts the same cumulative work identity.
    hasher = hashlib.sha256()
    for table, key in (("versions", "root"), ("revisions", "id")):
        for row in db.execute(f"SELECT {key},digest FROM {table} ORDER BY {key}"):
            hasher.update(dumps(list(row)))
    identity = "migration-" + model + "-" + hasher.hexdigest()[:32]
    manager = Maintenance(store)
    reservations = Reservations(store)
    # An index can need reconstruction again after a completed maintenance
    # operation. Give that new operation its own identity, while an interrupted
    # operation keeps its captured policy and consumed work on every restart.
    base_identity, suffix = identity, 0
    while True:
        try:
            prior = manager.get(identity)
        except RuntimeFault as error:
            if error.code != "not_found":
                raise
            break
        if prior["status"] != "completed":
            policy = CapacityPolicy.restore(prior["policy"])
            break
        suffix += 1
        identity = base_identity + "-" + str(suffix)
    # No other owner can be writing these abandoned temporary allocations.
    for old in reservations.held():
        if old["model"] == model and old["purpose"] == "migration":
            reservations.release(old["id"])
    created = False

    @contextmanager
    def guard(size):
        nonlocal created
        if not created:
            manager.create(identity, model, "migration", {}, "sha256:" + hasher.hexdigest(), policy)
            created = True
        allocation = "migration-" + str(uuid4())
        reservations.acquire(allocation, model, "migration", size * 4 + 262144, policy)
        lease = None
        started = time.monotonic()
        work = max(1, (size + 63) // 64)
        try:
            # A process loss charges only this phase's reserved slice. It cannot
            # refill the installation's cumulative 100M-work / 900s envelope.
            # One large structural unit may need more than the ordinary query
            # deadline. The journal still shares one finite operation envelope
            # across all units and charges an interrupted lease conservatively.
            lease = manager.claim(identity, work=work, milliseconds=MAINTENANCE_SECONDS * 1000)
            if lease is None or lease["lease_work"] < work:
                raise RuntimeFault("resource_exhausted", "Migration exhausted its cumulative local budget")
            yield
            if (time.monotonic() - started) * 1000 > lease["lease_ms"]:
                raise RuntimeFault("resource_exhausted", "Migration phase exceeded its local deadline")
        finally:
            reservations.release(allocation)
            if lease:
                manager.finish(
                    identity,
                    lease["lease"],
                    work=lease["lease_work"],
                    milliseconds=min(lease["lease_ms"], int((time.monotonic() - started) * 1000)),
                )

    migrate_snapshots(db, guard=guard)
    if created:
        lease = manager.claim(identity, work=1, milliseconds=1)
        if lease:
            manager.finish(identity, lease["lease"], work=0, milliseconds=0, completed=True)
