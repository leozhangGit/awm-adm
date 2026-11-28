"""Active work occupancy is independent of immutable retained history.

Slots count durable stage records, not user messages. Parent and child work may
occupy separate slots; terminal records keep disk usage but release queue slots.
"""

from .policy import CapacityViolation

# SQL identifiers and status predicates are receiver-authored constants.
FAMILIES = {
    "requests": (
        "envelope",
        "status",
        ("succeeded", "failed", "cancelled", "inconclusive", "needs_input", "expired", "interrupted"),
    ),
    "episodes": ("data", "queue_status", ("accepted", "stopped", "cancelled", "rejected")),
    "source_jobs": (
        "data",
        "status",
        ("extracted", "failed", "cancelled", "stopped", "needs_input", "unsupported"),
    ),
    "source_episodes": (
        "data",
        "status",
        ("accepted", "rejected", "invalid", "partial", "inconclusive", "failed", "cancelled", "stopped"),
    ),
    "chat_work": (
        "body",
        "status",
        (
            "succeeded",
            "failed",
            "cancelled",
            "needs_input",
            "needs_clarification",
            "unsupported",
            "completed",
            "ready",
            "prepared",
        ),
    ),
    "interpretations": (
        "data",
        "status",
        ("ready", "needs_clarification", "unsupported", "failed", "cancelled", "needs_input"),
    ),
    "learning_receipts": (
        "data",
        "status",
        ("accepted", "rejected", "invalid", "partial", "cancelled", "inconclusive"),
    ),
}


def predicate(status, terminal):
    return status + " NOT IN (" + ",".join("'" + s + "'" for s in terminal) + ")"


def extend(db):
    names = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "episodes" in names:
        # SQLite 3.40 in the supported container does not permit JSON functions
        # in schema expressions with trusted_schema=OFF. Keep that isolation;
        # index an explicit receiver-maintained status alongside exact JSON.
        old_index = db.execute(
            "SELECT sql FROM sqlite_master WHERE type='index' AND name='capacity_active_episodes'"
        ).fetchone()
        if old_index and "json_extract" in old_index[0]:
            db.execute("DROP INDEX capacity_active_episodes")
        if "queue_status" not in {r[1] for r in db.execute("PRAGMA table_info(episodes)")}:
            db.execute("ALTER TABLE episodes ADD COLUMN queue_status TEXT")
        db.execute(
            "UPDATE episodes SET queue_status=json_extract(data,'$.status') WHERE queue_status IS NULL"
        )
    for table, (_, status, terminal) in FAMILIES.items():
        if table in names:
            db.execute(
                f"CREATE INDEX IF NOT EXISTS capacity_active_{table} ON {table}({status}) WHERE {predicate(status, terminal)}"
            )


def usage(db):
    items, size = 0, 0
    for table, (body, status, terminal) in FAMILIES.items():
        count, nbytes = db.execute(
            f"SELECT count(*),coalesce(sum(length({body})),0) FROM {table} WHERE {predicate(status, terminal)}"
        ).fetchone()
        items += count
        size += nbytes
    return items, size


def check(store, db, addition, *, items=1):
    count, size = usage(db)
    policy = getattr(store, "capacity_policy", None)
    for resource, current, extra, limit in (
        ("active_work_items", count, items, store.limits.queue_items_per_adm),
        ("active_work_bytes", size, addition, store.limits.queue_bytes_per_adm),
    ):
        if current + extra > limit:
            raise CapacityViolation(
                resource,
                "active_queue",
                current + extra,
                limit,
                current=current,
                policy_revision=policy.identity if policy else None,
            )
