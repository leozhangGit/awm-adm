from uuid import uuid4

import pytest

from awm_adm.capacity.policy import CapacityViolation
from awm_adm.capacity.queues import usage
from awm_adm.runtime.protocol import dumps

from .test_application import app_runtime as app_runtime
from .test_application import envelope, execute, tank


def test_completed_history_does_not_occupy_active_request_slots(app_runtime):
    rt = app_runtime
    key = tank(rt)
    rt.store.limits = rt.store.limits.model_copy(update={"queue_items_per_adm": 1})
    first = rt.coordinator.submit(key, envelope("first"))
    with pytest.raises(CapacityViolation) as error:
        rt.coordinator.submit(key, envelope("blocked"))
    assert error.value.diagnostic["scope"] == "active_queue"
    done = execute(rt, key)
    assert done["status"] == "succeeded"
    with rt.store.db(key) as db, rt.store.transaction(db):
        row = dict(db.execute("SELECT * FROM requests WHERE id=?", (first["request_id"],)).fetchone())
        columns = [c for c in row if c != "seq"]
        for n in range(1001):
            extra = row | {"id": str(uuid4()), "idem": f"history-{n}", "result_id": str(uuid4())}
            db.execute(
                f"INSERT INTO requests({','.join(columns)}) VALUES({','.join('?' for _ in columns)})",
                [extra[k] for k in columns],
            )
        assert usage(db)[0] == 0
    assert rt.coordinator.submit(key, envelope("first"))["request_id"] == first["request_id"]
    assert rt.coordinator.submit(key, envelope("next"))["status"] == "received"
    with rt.store.db(key) as db:
        assert usage(db)[0] == 1
        assert db.execute("SELECT count(*) FROM requests").fetchone()[0] == 1003


def test_completed_source_history_releases_queue_but_pending_source_work_counts(app_runtime):
    rt = app_runtime
    key = tank(rt)
    with rt.store.db(key) as db, rt.store.transaction(db):
        db.executemany(
            "INSERT INTO source_jobs(id,idem,digest,pipeline,status,data) VALUES(?,?,?,?,'extracted',?)",
            ((f"s{n}", f"s{n}", "d", f"p{n}", dumps({"status": "extracted"})) for n in range(1001)),
        )
        assert usage(db)[0] == 0
        db.execute("UPDATE source_jobs SET status='awaiting_provider' WHERE id='s0'")
        assert usage(db)[0] == 1
    rt.store.limits = rt.store.limits.model_copy(update={"queue_items_per_adm": 1})
    with pytest.raises(CapacityViolation):
        rt.coordinator.submit(key, envelope())
