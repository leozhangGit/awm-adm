from uuid import uuid4

import pytest

from awm_adm.capacity.maintenance import Maintenance
from awm_adm.capacity.policy import CapacityPolicy
from awm_adm.runtime.protocol import RuntimeFault

from .test_application import app_runtime as app_runtime
from .test_runtime import runtime as runtime


def job(runtime, work=100, ms=100):
    key = runtime.create("Maintenance fixture")["id"]
    manager = Maintenance(runtime.store)
    item = manager.create(
        "operation",
        key,
        "validation",
        {"revision": runtime.store.info(key)["revision_id"]},
        "sha256:" + "0" * 64,
        CapacityPolicy(),
        max_work=work,
        max_ms=ms,
    )
    return manager, item


def test_phases_share_budget_and_same_identity_never_refills(runtime):
    manager, item = job(runtime)
    lease = manager.claim(item["id"], work=60, milliseconds=70)
    after = manager.finish(
        item["id"], lease["lease"], work=40, milliseconds=50, checkpoint={"phase": "index"}
    )
    assert after["used_work"] == 40 and after["checkpoint"] == {"phase": "index"}
    lease = manager.claim(item["id"], work=100, milliseconds=100)
    assert lease["lease_work"] == 60 and lease["lease_ms"] == 50
    manager.finish(item["id"], lease["lease"], work=60, milliseconds=20)
    assert manager.claim(item["id"]) is None
    assert manager.get(item["id"])["status"] == "inconclusive"
    same = manager.create(
        "operation",
        item["model"],
        "validation",
        item["context"],
        item["input_digest"],
        CapacityPolicy(),
        max_work=100,
        max_ms=100,
    )
    assert same["used_work"] == 100
    with pytest.raises(RuntimeFault, match="different pinned input"):
        manager.create(
            "operation",
            item["model"],
            "validation",
            {"revision": "other"},
            item["input_digest"],
            CapacityPolicy(),
        )


def test_restart_charges_lost_slice_and_refuses_old_lease(runtime):
    manager, item = job(runtime)
    lease = manager.claim(item["id"], work=40, milliseconds=20)
    runtime.store.generation = str(uuid4())
    restarted = Maintenance(runtime.store)
    state = restarted.get(item["id"])
    assert state["used_work"] == 40 and state["used_ms"] == 20
    with pytest.raises(RuntimeFault, match="lease"):
        manager.finish(item["id"], lease["lease"], work=1, milliseconds=1)
    next_lease = restarted.claim(item["id"], work=100, milliseconds=100)
    assert next_lease["lease_work"] == 60 and next_lease["lease_ms"] == 80


def test_cancel_fences_late_completion_and_checkpoint_damage_is_not_progress(runtime):
    manager, item = job(runtime)
    lease = manager.claim(item["id"], work=10, milliseconds=10)
    manager.finish(item["id"], lease["lease"], work=2, milliseconds=3, checkpoint={"phase": "read"})
    lease = manager.claim(item["id"], work=10, milliseconds=10)
    state = manager.cancel(item["id"])
    assert state["status"] == "cancelled" and state["used_work"] == 12
    with pytest.raises(RuntimeFault):
        manager.finish(item["id"], lease["lease"], work=2, milliseconds=2, completed=True)
    with runtime.store.db() as db:
        db.execute("UPDATE maintenance_jobs SET checkpoint='{}' WHERE id=?", (item["id"],))
    with pytest.raises(RuntimeFault, match="checkpoint digest"):
        manager.get(item["id"])


def test_real_compute_phases_share_one_journal_and_keep_query_defaults(runtime):
    from awm_adm.capacity.maintenance import capture, limits

    key = runtime.create("Shared local work")["id"]
    info = runtime.store.info(key)
    owner = {"local_maintenance": capture("checked-phases", key, info, runtime.settings.values.capacity)}
    original = runtime.limits()
    pinned = runtime.store.revision(key, handle=True)
    task = {
        "operation": "export",
        "snapshot": pinned["snapshot"],
        "context": pinned["context"],
        "limits": limits(runtime, owner),
    }
    first = runtime.supervisor.run(task)
    second = runtime.supervisor.run(task)
    record = Maintenance(runtime.store).get("checked-phases")
    assert record["used_work"] == first["work"] + second["work"]
    assert record["used_ms"] > 0 and record["lease"] is None
    assert runtime.limits() == original


def test_child_capacity_diagnostic_exposes_only_fixed_reason_and_accounting(runtime):
    with pytest.raises(RuntimeFault) as failure:
        runtime.supervisor.run(
            {
                "operation": "prepare",
                "mode": "backward",
                "snapshot": None,
                "limits": {**runtime.limits(), "max_work": 1},
            }
        )
    assert failure.value.code == "resource_exhausted"
    details = failure.value.local_diagnostic
    assert set(details) == {"reason", "work", "elapsed_ms", "work_limit", "time_limit_ms", "exhausted"}
    assert details["work_limit"] == 1 and details["exhausted"] == ["work"]
    assert details["reason"] == "local_budget" and details["work"] > 1
    assert details["elapsed_ms"] >= 0


@pytest.mark.parametrize("operation", ["sources", "language"])
def test_registry_validation_and_staging_share_one_captured_operation(app_runtime, operation):
    from .test_sources import install

    rt = app_runtime
    key = rt.create("Shared registry budget")["id"]
    with rt.store.db() as db:
        before = {r[0] for r in db.execute("SELECT id FROM maintenance_jobs")}
    if operation == "sources":
        install(rt, key)
    else:
        rt.language.set_vocabulary(
            key,
            {
                "expected_revision": rt.store.info(key)["revision_id"],
                "expected_generation": 0,
                "vocabulary": {"aliases": {}},
            },
        )
    with rt.store.db() as db:
        added = [r[0] for r in db.execute("SELECT id FROM maintenance_jobs") if r[0] not in before]
    assert len(added) == 1
    record = Maintenance(rt.store).get(added[0])
    assert record["used_work"] > 0 and record["used_ms"] > 0
    assert record["lease"] is None
    assert rt.learning.usage()["calls"] == 0


def test_source_publication_retains_captured_capacity_during_settings_change(app_runtime, monkeypatch):
    from .test_sources import install

    rt = app_runtime
    key = rt.create("Captured source capacity")["id"]
    original = rt.sources.compute

    def checked_then_lower(*args, **kwargs):
        value = original(*args, **kwargs)
        rt.settings._apply(
            rt.settings.values.model_copy(
                update={"capacity": rt.settings.values.capacity.model_copy(update={"source_identities": 1})}
            )
        )
        return value

    monkeypatch.setattr(rt.sources, "compute", checked_then_lower)
    sources = [
        {
            "source_id": name,
            "attribution": "Authored fixture",
            "evidence_group": "fixture",
            "allow_external": False,
        }
        for name in ("one", "two")
    ]
    assert len(install(rt, key, sources=sources)["sources"]) == 2
    assert rt.settings.values.capacity.source_identities == 1
