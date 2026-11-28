import sqlite3

import pytest

from awm_adm.capacity import registries
from awm_adm.runtime.protocol import RuntimeFault

from .test_application import app_runtime as app_runtime
from .test_application import client, tank


@pytest.fixture
def db(tmp_path):
    db = sqlite3.connect(tmp_path / "registry.db", isolation_level=None)
    registries.extend(db)
    yield db
    db.close()


def test_full_registry_roundtrip_and_bounded_pinned_pages(db):
    document = {"aliases": {f"alias{i:05d}": [f"sample.entry{i:05d}"] for i in range(65536)}}
    ref = registries.capture(db, "language", 1, document)
    assert registries.resolve(db, ref) == document
    first = registries.page(db, "language", 1, "aliases", owner="one")
    assert len(first["items"]) == 100 and first["total"] == 65536 and not first["complete"]
    assert first["items"][0]["name"] == "alias00000"
    second = registries.page(db, "language", 1, "aliases", first["next_cursor"], owner="one")
    assert second["items"][0]["name"] == "alias00100"
    with pytest.raises(RuntimeFault, match="another generation"):
        registries.page(db, "language", 1, "aliases", first["next_cursor"], owner="two")
    older = registries.capture(db, "language", 2, {"aliases": {"new": ["sample.new"]}})
    assert older != ref
    with pytest.raises(RuntimeFault):
        registries.page(db, "language", 2, "aliases", first["next_cursor"], owner="one")
    assert registries.resolve(db, ref) == document


def test_registry_corruption_never_looks_like_empty_and_failed_save_is_atomic(db):
    ref = registries.capture(db, "language", 1, {"aliases": {"alias": ["sample.name"]}})
    db.execute("DELETE FROM registry_members WHERE document=?", (ref["digest"],))
    with pytest.raises(RuntimeFault, match="incomplete"):
        registries.page(db, "language", 1, "aliases")
    before = db.execute("SELECT count(*) FROM registry_values").fetchone()[0]
    with pytest.raises(RuntimeFault):
        registries.save(db, "language", {"aliases": {"valid": ["sample.name"]}, "parameter_units": "wrong"})
    assert db.execute("SELECT count(*) FROM registry_values").fetchone()[0] == before


def test_empty_registries_are_namespaced_and_oversized_detail_is_explicit(db):
    a, b = registries.save(db, "language", {}), registries.save(db, "sources", {})
    assert a != b
    assert registries.resolve(db, a) == registries.resolve(db, b) == {}
    assert registries.members(db, a, "aliases")["complete"]
    large = registries.save(db, "language", {"aliases": {"large": "x" * 600000}})
    page = registries.members(db, large, "aliases")
    assert page["items"][0]["detail_required"]
    assert page["items"][0]["value"] is None
    assert registries.resolve(db, large)["aliases"]["large"] == "x" * 600000


def test_registry_and_artifact_http_bounds(app_runtime):
    key = tank(app_runtime)
    with client(app_runtime) as c:
        reply = c.get(f"/api/v1/adms/{key}/registry", params={"kind": "language", "collection": "aliases"})
        assert reply.status_code == 200
        assert reply.json()["total"] == 0 and reply.json()["complete"]
        assert c.get(f"/api/v1/adms/{key}/artifacts/invalid").status_code == 422
        assert c.get(f"/api/v1/adms/{key}/model").status_code == 200


def test_staged_metadata_is_inactive_until_checked_install_and_lower_limits_allow_shrink(app_runtime):
    from awm_adm.capacity.policy import CapacityPolicy

    rt = app_runtime
    key = tank(rt)
    original = rt.store.info(key)
    document = {"aliases": {f"label{i}": ["tanks"] for i in range(200)}}
    policy = CapacityPolicy(language_entries=256)
    ref = registries.stage_owned(rt.store, key, "language", document, policy=policy)
    assert rt.language.generation(key) == 0
    assert rt.store.info(key)["theory_version"] == original["theory_version"]
    with rt.store.db(key) as db, rt.store.transaction(db):
        registries.install_ref(rt.store, db, "language", 1, ref, policy=policy)
    lower = CapacityPolicy(language_entries=128)
    smaller = {"aliases": dict(list(document["aliases"].items())[:199])}
    shrunk = registries.stage_owned(rt.store, key, "language", smaller, policy=lower)
    with rt.store.db(key) as db, rt.store.transaction(db):
        registries.install_ref(rt.store, db, "language", 2, shrunk, policy=lower)
    with pytest.raises(RuntimeFault) as error:
        with rt.store.db(key) as db, rt.store.transaction(db):
            registries.install_ref(rt.store, db, "language", 3, ref, policy=lower)
    assert error.value.code == "capacity_exceeded"
    assert rt.language.generation(key) == 2
    assert len(rt.language.vocabulary(key)["vocabulary"]["aliases"]) == 199
    assert rt.learning.usage()["calls"] == 0


def test_interrupted_staging_never_publishes_registry_marker(app_runtime):
    from awm_adm.engine import Budget
    from awm_adm.engine.errors import ResourceLimit

    rt = app_runtime
    key = tank(rt)
    document = {"aliases": {f"label{i:05d}": ["tanks"] for i in range(1000)}}
    checksum, size = registries.identity({"kind": "language", "document": document})
    with pytest.raises(ResourceLimit):
        registries.stage_owned(rt.store, key, "language", document, budget=Budget(size // 64 + 150, 60))
    with rt.store.db(key) as db:
        assert db.execute("SELECT 1 FROM registry_documents WHERE digest=?", (checksum,)).fetchone() is None
    assert rt.language.generation(key) == 0
    ref = registries.stage_owned(rt.store, key, "language", document, budget=Budget(100000, 60))
    with rt.store.read_db(key) as db:
        assert registries.resolve(db, ref) == document


@pytest.mark.parametrize("failure_stage", ["budget", "reservation"])
def test_refused_metadata_staging_releases_lock_and_preserves_failure(
    app_runtime, monkeypatch, failure_stage
):
    from awm_adm.capacity.policy import CapacityViolation
    from awm_adm.capacity.reservations import Reservations
    from awm_adm.engine import Budget
    from awm_adm.engine.errors import ResourceLimit

    rt = app_runtime
    key = tank(rt)
    before = rt.store.info(key)
    document = {"aliases": {f"label{i}": ["tanks"] for i in range(100)}}
    expected = ResourceLimit if failure_stage == "budget" else CapacityViolation
    with monkeypatch.context() as patch:
        if failure_stage == "reservation":

            def refuse(*args, **kwargs):
                raise CapacityViolation("model_storage_bytes", "storage", 2, 1)

            patch.setattr(Reservations, "acquire", refuse)
        with pytest.raises(expected):
            registries.stage_owned(
                rt.store,
                key,
                "language",
                document,
                budget=Budget(1, 60) if failure_stage == "budget" else None,
            )
    lock = rt.store._registry_staging_locks[key]
    acquired = lock.acquire(blocking=False)
    assert acquired, "Refused staging must not leave the model's lock held"
    lock.release()
    assert not Reservations(rt.store).held()
    with rt.store.db() as db:
        assert not db.execute("SELECT 1 FROM maintenance_jobs WHERE status='running'").fetchone()
    ref = registries.stage_owned(rt.store, key, "language", document, budget=Budget(100000, 60))
    with rt.store.read_db(key) as db:
        assert registries.resolve(db, ref) == document
    assert rt.store.info(key) == before
    assert rt.language.generation(key) == 0
