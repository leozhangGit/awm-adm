import sqlite3
from unittest.mock import patch

import pytest

from awm_adm.runtime.handles import MARKER, SnapshotHandle, decode_task, encode_task
from awm_adm.runtime.protocol import RuntimeFault, dumps

from .test_application import app_runtime as app_runtime
from .test_application import envelope, execute, tank


def test_query_uses_pinned_readonly_handle_without_transport_snapshot(app_runtime):
    rt = app_runtime
    key = tank(rt)
    with patch(
        "awm_adm.capacity.artifacts.ArtifactRepository.resolve",
        side_effect=AssertionError("packed entire snapshot"),
    ):
        pinned = rt.store.revision(key, handle=True)
        assert isinstance(pinned["snapshot"], SnapshotHandle)
        wire = encode_task({"snapshot": pinned["snapshot"]})
        assert len(dumps(wire)) < 2048
        with decode_task(wire) as task:
            package = task["snapshot"]
            with pytest.raises(sqlite3.OperationalError):
                package.files.repo.db.execute("DELETE FROM model_artifacts")
        result = rt.coordinator.submit(key, envelope())
        done = execute(rt, key)
        assert done["request_id"] == result["request_id"]
        assert done["status"] == "succeeded"
        current = rt.store.info(key)
        rt.store.change(key, current["policy_epoch"], mode="forward")
        with decode_task(wire) as task:
            assert task["snapshot"].manifest == package.manifest


def test_public_json_cannot_forge_a_handle_or_replace_its_revision(app_runtime):
    rt = app_runtime
    key = tank(rt)
    with pytest.raises(RuntimeFault, match="public document"):
        encode_task({"snapshot": {MARKER: 0}})
    view = rt.store.revision(key, handle=True)
    wire = encode_task({"snapshot": view["snapshot"]})
    wire["handles"][0]["row_digest"] = "changed"
    with pytest.raises(RuntimeFault, match="reference changed"):
        with decode_task(wire):
            pass
