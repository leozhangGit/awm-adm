"""Exact historical publication differences over pinned immutable model indexes."""

import base64
import json

from ..engine.artifacts import digest
from ..learning.changes import description
from ..runtime.protocol import RuntimeFault, dumps, loads

SQL = """WITH differences AS (
    SELECT a.symbol,a.digest AS before_digest,a.origin AS before_origin,
           b.digest AS after_digest,b.origin AS after_origin
    FROM model_symbols a LEFT JOIN model_symbols b ON b.manifest=? AND b.symbol=a.symbol
    WHERE a.manifest=? AND (b.symbol IS NULL OR a.digest!=b.digest OR a.origin!=b.origin)
    UNION ALL
    SELECT b.symbol,NULL,NULL,b.digest,b.origin FROM model_symbols b
    LEFT JOIN model_symbols a ON a.manifest=? AND a.symbol=b.symbol
    WHERE b.manifest=? AND a.symbol IS NULL
) """


def page(store, model, receipt, cursor=None, limit=100):
    if type(limit) is not int or not 1 <= limit <= 100:
        raise RuntimeFault("invalid_input", "Change pages contain at most 100 records")
    with store.db(model) as db:
        row = db.execute("SELECT status,data FROM learning_receipts WHERE id=?", (receipt,)).fetchone()
        if row is None:
            raise RuntimeFault("not_found", "Unknown publication receipt")
        data = loads(row["data"])
        if (
            row["status"] != "accepted"
            or not data.get("accepted_revision")
            or not data.get("decision_revision")
        ):
            raise RuntimeFault("not_ready", "This receipt has no complete accepted revision binding")
    with (
        store.artifact_view(model, data["decision_revision"]) as before,
        store.artifact_view(model, data["accepted_revision"]) as after,
    ):
        binding = {
            "adm_id": model,
            "receipt_id": receipt,
            "before_revision": before.revision,
            "after_revision": after.revision,
            "before_manifest": before.manifest,
            "after_manifest": after.manifest,
        }
        last = ""
        if cursor:
            try:
                if len(cursor) > 2048:
                    raise ValueError
                decoded = json.loads(base64.urlsafe_b64decode(cursor))
                if (
                    set(decoded) != {"binding", "after"}
                    or decoded["binding"] != binding
                    or not isinstance(decoded["after"], str)
                ):
                    raise ValueError
                last = decoded["after"]
            except (ValueError, TypeError):
                raise RuntimeFault(
                    "stale_cursor", "Change cursor belongs to a different publication"
                ) from None
        params = (after.manifest, before.manifest, before.manifest, after.manifest)
        total = before.db.execute(SQL + "SELECT count(*) FROM differences", params).fetchone()[0]
        report = (data.get("effects") or {}).get("change_report")
        if report and report["total"] != total:
            raise RuntimeFault("corrupt_store", "Publication differences disagree with the retained receipt")
        rows = before.db.execute(
            SQL + "SELECT * FROM differences WHERE symbol>? ORDER BY symbol LIMIT ?",
            (*params, last, limit + 1),
        ).fetchall()
        entries, used = [], 0
        for row in rows[:limit]:
            symbol = row["symbol"]
            a = before.declaration(symbol) if row["before_digest"] else None
            b = after.declaration(symbol) if row["after_digest"] else None
            changed = []
            for name, value in (b or {}).get("dependencies", {}).items():
                prior = before.db.execute(
                    "SELECT digest FROM model_symbols WHERE manifest=? AND symbol=?", (before.manifest, name)
                ).fetchone()
                if prior is None or prior[0] != value:
                    changed.append(name)
            unchanged_body = a is not None and b is not None and a["declaration"] == b["declaration"]
            kind = (
                "added"
                if a is None
                else "removed"
                if b is None
                else "definition_changed"
                if not unchanged_body
                else "preserved_dependent"
                if changed
                else "evidence_changed"
            )
            entry = {
                "symbol": symbol,
                "kind": kind,
                "before": description(a["declaration"]) if a else None,
                "after": description(b["declaration"]) if b else None,
                "before_declaration": row["before_digest"],
                "after_declaration": row["after_digest"],
                "before_support": row["before_origin"],
                "after_support": row["after_origin"],
                "changed_dependencies": sorted(changed)[:100],
                "dependencies_complete": len(changed) <= 100,
                "changed_dependency_count": len(changed),
                "definition_details": {
                    side: {
                        "revision_id": view.revision,
                        "digest": item["digest"],
                        "support_digest": item["origin"],
                    }
                    if item
                    else None
                    for side, view, item in (("before", before, a), ("after", after, b))
                },
            }
            charge = len(dumps(entry))
            if entries and used + charge > 524288:
                break
            entries.append(entry)
            used += charge
            last = symbol
        more = len(rows) > len(entries)
        return {
            **binding,
            "binding_digest": digest(dumps(binding)),
            "total": total,
            "items": entries,
            "complete": not more,
            "next_cursor": base64.urlsafe_b64encode(dumps({"binding": binding, "after": last})).decode()
            if more
            else None,
        }
