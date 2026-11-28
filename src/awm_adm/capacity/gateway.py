"""Two-phase storage partition for the gateway's separately owned volume.

The app charges the larger old/new allocation until the gateway acknowledges the
new one. A dropped synchronization response cannot free capacity prematurely.
"""

from ..runtime.protocol import RuntimeFault
from .reservations import outstanding


def synchronize(store, policy, report):
    report = report or {"revision": 0, "limit": 67_108_864, "allocated": 0}
    if set(report) != {"revision", "limit", "allocated"} or any(
        type(v) is not int or not 0 <= v <= 1_099_511_627_776 for v in report.values()
    ):
        raise RuntimeFault("invalid_input", "Invalid gateway capacity report")
    with store.lock, store.db() as db, store.transaction(db):
        row = db.execute("SELECT * FROM gateway_capacity WHERE id=1").fetchone()
        acknowledged = report["revision"] == row["revision"] and report["limit"] == row["requested"]
        requested = policy.gateway_allocation
        charged = max(report["allocated"], report["limit"], requested, 0 if acknowledged else row["charged"])
        if (
            charged > row["charged"]
            and store.disk_usage() + outstanding(db) + charged + 65536 > policy.installation_storage_bytes
        ):
            # Keep the established partition when a larger one cannot fit. No
            # new dispatch is authorized by this synchronization response.
            return {"revision": row["revision"], "limit": row["requested"], "available": False}
        revision = row["revision"] + (requested != row["requested"])
        db.execute(
            "UPDATE gateway_capacity SET revision=?,requested=?,charged=? WHERE id=1",
            (revision, requested, charged),
        )
        return {"revision": revision, "limit": requested, "available": True}
