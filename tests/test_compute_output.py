import gc
from unittest.mock import patch

import pytest

from awm_adm.capacity.policy import CapacityPolicy
from awm_adm.capacity.reservations import Reservations
from awm_adm.engine import Instance
from awm_adm.engine.conformance import EMPTY_POLICY
from awm_adm.engine.streams import open_archive, write
from awm_adm.runtime.output import OutputStage, StagedSnapshot, sink
from awm_adm.runtime.protocol import RuntimeFault, pack

from .test_application import app_runtime as app_runtime
from .test_large_artifact_views import budget, model


def test_archive_view_checks_exact_bytes_without_extracting_payload(tmp_path):
    instance = Instance(model(2048), budget=budget())
    package = instance.export_snapshot(large=True, budget=budget())
    path = tmp_path / "snapshot.adm"
    with path.open("wb") as output:
        write(package, output)
    owned, metadata = open_archive(path)
    assert metadata["artifact_count"] == len(package.files)
    assert list(tmp_path.iterdir()) == [path]
    for name in package.files:
        assert owned.files[name] == package.files[name]
    path.write_bytes(b"changed")
    with pytest.raises(Exception, match="replaced"):
        owned.files[next(iter(owned.files))]


def test_large_compute_output_publishes_through_owned_stage(app_runtime):
    rt = app_runtime
    # Exercise the new structural path without enabling its operator profile.
    rt.store.capacity_policy = CapacityPolicy(artifacts=8192)
    instance = Instance(model(2048), budget=budget())
    key = rt.store.reserve("large-output")
    rt.store.install(
        key,
        {"context": instance.info(), "snapshot": instance.export_snapshot(large=True, budget=budget())},
        "backward",
    )
    pinned = rt.store.revision(key, handle=True)
    with patch(
        "awm_adm.capacity.artifacts.ArtifactRepository.resolve", side_effect=AssertionError("whole pack")
    ):
        prepared = rt.supervisor.run(
            {
                "operation": "requirements",
                "snapshot": pinned["snapshot"],
                "context": pinned["context"],
                "policy": EMPTY_POLICY,
                "limits": {"max_work": 100_000_000, "max_duration_ms": 120000},
            },
            scope=key,
        )
        assert isinstance(prepared["snapshot"], StagedSnapshot)
        path = prepared["snapshot"].files.path
        assert path.exists()
        assert len(Reservations(rt.store).held()) == 1
        rt.store.change(key, pinned["context"]["policy_epoch"], prepared=prepared)
        assert not path.exists()
        assert not Reservations(rt.store).held()
        current = rt.store.revision(key, handle=True)
        assert current["context"]["theory_version"] == instance.model.version
        assert current["context"]["support_root"] == instance.info()["support_root"]


def test_abandoned_or_invalid_output_releases_only_private_staging(app_runtime):
    rt = app_runtime
    key = rt.create("stage")["id"]
    stage = OutputStage(rt.store, key, rt.store.capacity_policy)
    root = stage.root
    with pytest.raises(RuntimeFault):
        stage.decode({"$adm_snapshot_output": "../../other", "features": []})
    assert not root.exists()
    assert not Reservations(rt.store).held()

    stage = OutputStage(rt.store, key, CapacityPolicy(artifacts=8192))
    instance = Instance(model(2048), budget=budget())
    with sink(stage.descriptor):
        wire = pack(instance.export_snapshot(large=True, budget=budget()), budget=budget())
    result = stage.decode(wire)
    root = stage.root
    del result
    gc.collect()
    assert not root.exists()
    assert not Reservations(rt.store).held()


def test_startup_releases_abandoned_compute_stage_but_keeps_other_reservations(tmp_path):
    from awm_adm.runtime.service import Runtime

    from .test_application import configuration

    cfg = configuration(tmp_path / "service")
    rt = Runtime(cfg, start_scheduler=False)
    key = rt.create("Restart")["id"]
    stage = OutputStage(rt.store, key, rt.store.capacity_policy)
    (stage.root / "snapshot.adm").write_bytes(b"incomplete private output")
    Reservations(rt.store).acquire("unrelated", key, "other_staging", 1024, rt.store.capacity_policy)
    rt.close()
    rt = Runtime(cfg, start_scheduler=False)
    try:
        assert not stage.root.exists()
        assert [item["id"] for item in Reservations(rt.store).held()] == ["unrelated"]
    finally:
        rt.close()


def test_snapshot_connection_failure_releases_staging_reservation(app_runtime, monkeypatch):
    import sqlite3

    from awm_adm.capacity.staging import stage_snapshot

    rt = app_runtime
    key = rt.create("Staging failure")["id"]
    before = rt.store.info(key)
    package = Instance(model(3), budget=budget()).export_snapshot(large=True, budget=budget())
    acquire = Reservations.acquire
    connect = sqlite3.connect

    def fail_staging_connection(path, *args, **kwargs):
        if path == rt.store._path(key):
            raise sqlite3.OperationalError("injected staging connection failure")
        return connect(path, *args, **kwargs)

    with monkeypatch.context() as patcher:

        def reserve_then_fail(*args, **kwargs):
            result = acquire(*args, **kwargs)
            patcher.setattr(sqlite3, "connect", fail_staging_connection)
            return result

        patcher.setattr(Reservations, "acquire", reserve_then_fail)
        with pytest.raises(sqlite3.OperationalError, match="injected staging connection failure"):
            stage_snapshot(rt.store, key, package, [], rt.store.capacity_policy, budget())
    assert not Reservations(rt.store).held()
    lock = rt.store._staging_locks[key]
    assert lock.acquire(blocking=False)
    lock.release()
    assert rt.store.info(key) == before
    # An explicit fresh attempt can stage successfully without publishing it.
    assert stage_snapshot(rt.store, key, package, [], rt.store.capacity_policy, budget())
    assert not Reservations(rt.store).held()
    assert rt.store.info(key) == before
