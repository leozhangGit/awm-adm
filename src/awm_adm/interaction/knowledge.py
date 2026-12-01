"""Search accepted artifacts without asking users to select an owner epoch."""

from ..learning.service import fault, fingerprint
from ..runtime.protocol import dumps, loads
from ..teaching.review import carrier


def text(value, *, depth=0):
    if depth > 5:
        return "…"
    if isinstance(value, str):
        return value[:2000]
    if value is None:
        return "none"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (float, int)):
        return str(value)
    if isinstance(value, list):
        return "; ".join(text(v, depth=depth + 1) for v in value[:16])[:3000]
    if isinstance(value, dict):
        return "; ".join(f"{k}: {text(v, depth=depth + 1)}" for k, v in list(value.items())[:16])[:3000]
    return ""


def expression(value, depth=0):
    if depth > 8 or not isinstance(value, dict):
        return "bounded expression"
    op = value.get("op", "expression")
    if op == "literal":
        return text(value.get("value"))
    if op == "var":
        return value["name"]
    if op == "call":
        return (
            value["function"]
            + "("
            + ", ".join(f"{k}={expression(v, depth + 1)}" for k, v in value.get("args", {}).items())
            + ")"
        )
    symbols = {
        "add": " + ",
        "sub": " − ",
        "mul": " × ",
        "eq": " = ",
        "lt": " < ",
        "le": " ≤ ",
        "gt": " > ",
        "ge": " ≥ ",
        "and": " and ",
        "or": " or ",
    }
    args = value.get("args")
    if isinstance(args, list):
        values = [expression(v, depth + 1) for v in args[:16]]
        return "(" + symbols[op].join(values) + ")" if op in symbols else op + "(" + ", ".join(values) + ")"
    return op + ": " + text({k: v for k, v in value.items() if k != "op"})


def describe(declaration):
    kind = declaration["kind"]
    if kind == "type":
        return carrier(declaration["type"])
    if kind in {"function", "assertion"}:
        inputs = (
            "; ".join(f"{k}: {carrier(v)}" for k, v in declaration.get("params", {}).items()) or "No inputs"
        )
        result = carrier(declaration["returns"]) if kind == "function" else "true or false"
        return f"{inputs}. Returns {result}. Rule: {expression(declaration.get('body'))}"
    return kind.capitalize() + ": " + text(declaration)


def _evidence_view(value, artifacts):
    content = value["content"]
    result = {"name": value["origin"], "description": value["scope"], "excerpt": ""}
    if isinstance(content, str):
        result["excerpt"] = content[:2000]
    elif isinstance(content, dict):
        profile = content.get("profile")
        if profile == "awm-adm-teaching-intent/1":
            result["name"] = "Recorded teaching intent"
            result["excerpt"] = "\n".join(i["text"] for i in content["inputs"])[:2000]
            result["teaching_intent"] = content
        elif profile == "awm-adm-source-evidence/1":
            result["name"] = content.get("record", {}).get("origin", "Supplied source")
            result["excerpt"] = text(content.get("content", ""))
        elif profile == "awm-adm-projected-fact/1":
            claim = content["claim"]
            result["name"] = f"{claim['entity_id']} · {claim['predicate']}"
            cell = content["cell"]
            when = (
                f"At {cell['effective_from']}."
                if cell["kind"] == "point"
                else f"From {cell['effective_from']} until {cell['effective_to']} (exclusive)."
            )
            result["description"] = (
                f"Source assertion: {text(claim['value']['value'])} {claim['unit']}. {when}"
            )
            source = artifacts.get(content.get("source_evidence"), {}).get("content", {})
            original = source.get("content") if isinstance(source, dict) else None
            if isinstance(original, str):
                span = claim["source"]
                result["excerpt"] = original.encode()[span["start_byte"] : span["end_byte"]].decode("utf-8")[
                    :2000
                ]
        elif isinstance(content.get("summary"), str):
            result["excerpt"] = content["summary"][:2000]
        elif isinstance(content.get("interfaces"), dict):
            result["excerpt"] = "Finite interfaces: " + ", ".join(content["interfaces"])[:2000]
    return result


def evidence_view(value, artifacts):
    # Generic evidence may carry arbitrary user-authored content. Displaying it
    # must not interpret an unfamiliar/malformed profile as executable authority.
    try:
        return _evidence_view(value, artifacts)
    except (KeyError, TypeError, ValueError, AttributeError):
        return {"name": value["origin"], "description": value["scope"], "excerpt": ""}


class EvidenceViews:
    def __init__(self, artifacts):
        self.artifacts = artifacts

    def __getitem__(self, key):
        return evidence_view(self.artifacts[key], self.artifacts)


def record(entry, artifacts, origin=None):
    value = artifacts[entry["digest"]]
    evidence = EvidenceViews(artifacts)
    if entry["role"] == "declaration":
        d = value["declaration"]
        row = {
            "id": entry["digest"],
            "name": value["symbol"],
            "kind": d["kind"],
            "category": "declaration",
            "description": describe(d),
            "definition": d,
            "evidence": [
                {
                    "id": eid,
                    "source": evidence[eid]["name"],
                    "kind": artifacts[eid]["evidence_kind"],
                    "description": evidence[eid]["description"],
                    **(
                        {"teaching_intent": evidence[eid]["teaching_intent"]}
                        if "teaching_intent" in evidence[eid]
                        else {}
                    ),
                }
                for eid in (origin or {}).get("evidence", [])
            ],
        }
        descriptions = []
        for eid in (origin or {}).get("evidence", []):
            content = artifacts[eid].get("content")
            if (
                isinstance(content, dict)
                and content.get("profile") == "adm-capability-description/1"
                and content.get("definition_digest") == entry["digest"]
                and content.get("symbol") == value["symbol"]
                and content.get("semantic_scope_verified") is False
                and isinstance(content.get("purpose"), str)
                and isinstance(content.get("scope"), str)
            ):
                descriptions.append(
                    {
                        "artifact_id": eid,
                        "purpose": content["purpose"][:2000],
                        "description_abbreviated": bool(content.get("fields_abbreviated", ["unknown"])),
                        "scope": content["scope"][:1000],
                        "authority": "provider_proposed",
                        "case_assurance": "historical_evidence_only",
                    }
                )
        if descriptions:
            row["capability"] = {
                "status": "available" if len(descriptions) == 1 else "conflicting",
                "descriptions": descriptions if len(descriptions) == 1 else [],
            }
        for eid in (origin or {}).get("evidence", []):
            if (
                isinstance(artifacts[eid].get("content"), dict)
                and artifacts[eid]["content"].get("profile") == "awm-adm-projected-fact/1"
            ):
                row.update(label=evidence[eid]["name"], description=evidence[eid]["description"])
                break
        if any(
            isinstance(artifacts[eid].get("content"), dict)
            and artifacts[eid]["content"].get("profile") == "awm-adm-source-dispute/1"
            for eid in (origin or {}).get("evidence", [])
        ):
            row["description"] += (
                " Current source support is on hold; this declaration cannot establish an answer until checked replacement evidence is accepted."
            )
    else:
        row = {
            "id": entry["digest"],
            "name": evidence[entry["digest"]]["name"],
            "kind": value["evidence_kind"],
            "category": "evidence",
            "description": evidence[entry["digest"]]["description"],
            "excerpt": evidence[entry["digest"]]["excerpt"],
            **(
                {"teaching_intent": evidence[entry["digest"]]["teaching_intent"]}
                if "teaching_intent" in evidence[entry["digest"]]
                else {}
            ),
        }
    return row


def search(runtime, key, *, query="", kind=None, after=0, limit=20, revision=None):
    from ..capacity.views import PAGE_BYTES

    with runtime.store.artifact_view(key) as view:
        if revision and revision != view.revision:
            fault("stale_context", "The accepted model changed. Search again to see its current knowledge")
        where = "manifest=? AND (? IS NULL OR kind=? OR category=?) AND instr(search_text,?)>0"
        args = (view.manifest, kind, kind, kind, query.casefold())
        total = view.db.execute(f"SELECT count(*) FROM model_search WHERE {where}", args).fetchone()[0]
        records = view.db.execute(
            f"SELECT digest,body FROM model_search WHERE {where} ORDER BY category,name,digest LIMIT ? OFFSET ?",
            (*args, limit, after),
        )
        items, size = [], 0
        for item in records:
            from ..engine.artifacts import digest

            payload = view.db.execute(
                "SELECT body FROM model_search_payloads WHERE digest=?", (item["body"],)
            ).fetchone()
            if payload is None or digest(payload[0]) != item["body"]:
                fault("index_pending", "Accepted knowledge search record needs checked reconstruction")
            row = loads(payload[0])
            charge = len(payload[0])
            if items and size + charge > PAGE_BYTES:
                break
            if charge > PAGE_BYTES:
                row = {k: row[k] for k in ("id", "name", "kind", "category")}
                row.update(
                    detail_required=True, description="Open the exact record to inspect its full content."
                )
                charge = len(dumps(row))
            size += charge
            items.append(row)
        next_offset = after + len(items)
        return {
            "revision_id": view.revision,
            "context": view.context,
            "query_digest": fingerprint({"query": query, "kind": kind}),
            "total": total,
            "items": items,
            "next_cursor": next_offset if next_offset < total else None,
            "complete": next_offset >= total,
        }
