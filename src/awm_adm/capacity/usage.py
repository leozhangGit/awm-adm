"""Read-only indexed measurements; no provider work or whole snapshot serialization."""

import time

from .policy import snapshot_sizes
from .registries import header
from .reservations import outstanding


def model_usage(store, key):
    policy = store.capacity_policy
    with store.artifact_view(key) as view:
        db, manifest = view.db, view.manifest
        counts = {
            "facts": db.execute(
                "SELECT count(*) FROM model_fact_symbols WHERE manifest=?", (manifest,)
            ).fetchone()[0],
            "declarations": db.execute(
                "SELECT count(*) FROM model_symbols WHERE manifest=?", (manifest,)
            ).fetchone()[0],
            "artifacts": db.execute(
                "SELECT count(*) FROM model_inventories WHERE manifest=?", (manifest,)
            ).fetchone()[0],
        }
        payload = db.execute(
            "SELECT coalesce(sum(bytes),0) FROM model_inventories WHERE manifest=?", (manifest,)
        ).fetchone()[0]
        payload, archive = snapshot_sizes(view.metadata, payload, counts["artifacts"], view.features)
        generations = {}
        for kind in ("sources", "language"):
            row = db.execute(
                "SELECT generation,digest FROM registry_versions WHERE kind=? ORDER BY generation DESC LIMIT 1",
                (kind,),
            ).fetchone()
            if row is None:
                continue
            ref = {"profile": "adm-registry-reference/1", "kind": kind, "digest": row[1]}
            meta = header(db, ref)
            generations[kind] = row[0]
            collections = [
                (field, meta.get(field))
                for field in ("sources", "aliases", "parameter_units", "parameter_roles", "value_aliases")
            ]
            if isinstance(meta.get("projection"), dict):
                collections += [
                    (field, meta["projection"].get(field)) for field in ("entities", "predicates", "cells")
                ]
            for field, data in collections:
                if isinstance(data, dict) and "$collection" in data:
                    count = db.execute(
                        "SELECT count(*) FROM registry_members WHERE document=? AND collection=?",
                        (row[1], data["$collection"]),
                    ).fetchone()[0]
                    if count != data["count"]:
                        from ..runtime.protocol import RuntimeFault

                        raise RuntimeFault(
                            "index_pending", "Registry capacity measurement needs checked reconstruction"
                        )
                    counts[{"sources": "source_identities", "cells": "scopes"}.get(field, field)] = count
        revision = view.revision
        measured = time.time()
        physical = store.disk_usage(key)
        with store.db() as registry:
            held = outstanding(registry, key)
    return {
        "adm_id": key,
        "revision_id": revision,
        "registry_generations": generations,
        "measured_at": measured,
        "measurement": "indexed_counts_and_allocated_file_bytes",
        "counts": counts,
        "snapshot_payload_bytes": payload,
        "snapshot_archive_bytes": archive,
        "retained_storage_bytes": physical,
        "reserved_future_bytes": held,
        "limits": policy.model_dump(),
        "note": "Payload bytes describe the pinned snapshot. Retained storage includes history, database journals and owned staging; reservations cover additional future writes.",
    }
