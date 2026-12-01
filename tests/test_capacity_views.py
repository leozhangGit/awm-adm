from unittest.mock import patch

import pytest

from awm_adm.runtime.protocol import RuntimeFault

from .test_application import app_runtime as app_runtime
from .test_application import tank
from .test_runtime import FIXTURES, pack, read_snapshot
from .test_runtime import runtime as runtime


def test_pages_and_exact_lookup_do_not_pack_the_snapshot(runtime):
    key = runtime.create("Page fixture", snapshot=pack(read_snapshot(FIXTURES / "tanks.adm")))["id"]
    with patch(
        "awm_adm.capacity.artifacts.ArtifactRepository.resolve", side_effect=AssertionError("whole snapshot")
    ):
        with runtime.store.artifact_view(key) as view:
            first = view.page(role="declaration", limit=1)
            assert first["total"] > 1
            assert first["complete"] is False
            assert len(first["items"]) == 1
            leaf = first["items"][0]["document"]
            exact = view.declaration(leaf["symbol"])
            assert exact["declaration"] == leaf["declaration"]
            all_items = list(first["items"])
            page = first
            while page["next_cursor"]:
                page = view.page(role="declaration", limit=1, cursor=page["next_cursor"])
                all_items.extend(page["items"])
            assert len(all_items) == first["total"]
            assert len({v["digest"] for v in all_items}) == first["total"]
            assert page["complete"] is True


def test_cursor_binding_survives_new_revision_but_cannot_mix_it(runtime):
    model = runtime.create("Pinned", snapshot=pack(read_snapshot(FIXTURES / "tanks.adm")))
    key = model["id"]
    with runtime.store.artifact_view(key) as view:
        old_revision = view.revision
        cursor = view.page(role="declaration", limit=1)["next_cursor"]
        with pytest.raises(RuntimeFault, match="Cursor"):
            view.page(role="evidence", cursor=cursor)
    runtime.store.change(key, model["policy_epoch"], mode="forward")
    with runtime.store.artifact_view(key) as view:
        with pytest.raises(RuntimeFault, match="Cursor"):
            view.page(role="declaration", cursor=cursor)
    with runtime.store.artifact_view(key, old_revision) as view:
        assert view.page(role="declaration", cursor=cursor)["items"]


def test_missing_index_is_not_empty_knowledge_and_checked_rebuild_restores_it(runtime):
    from awm_adm.capacity.views import rebuild

    key = runtime.create("Index repair", snapshot=pack(read_snapshot(FIXTURES / "tanks.adm")))["id"]
    with runtime.store.artifact_view(key) as view:
        manifest = view.manifest
        old = view.page(role="declaration")
    with runtime.store.db(key) as db:
        db.execute("DELETE FROM model_symbols WHERE manifest=?", (manifest,))
    with pytest.raises(RuntimeFault) as caught:
        with runtime.store.artifact_view(key):
            pass
    assert caught.value.code == "index_pending"
    with runtime.store.db(key) as db, runtime.store.transaction(db):
        rebuild(db, manifest)
    with runtime.store.artifact_view(key) as view:
        assert view.page(role="declaration") == old


def test_page_byte_bound_returns_detail_reference_without_truncating_artifact(runtime):
    from awm_adm.runtime.protocol import dumps

    key = runtime.create("Byte page", snapshot=pack(read_snapshot(FIXTURES / "tanks.adm")))["id"]
    with runtime.store.artifact_view(key) as view:
        page = view.page(byte_limit=1024)
        assert len(dumps(page["items"])) < 1300
        for item in page["items"]:
            if item.get("detail_required"):
                assert len(view.repo.get(item["digest"])) == item["bytes"]


def test_public_pages_and_artifact_bytes_are_revision_scoped(app_runtime, monkeypatch):
    from awm_adm.capacity.artifacts import ArtifactRepository

    from .test_application import client

    rt = app_runtime
    key = tank(rt)
    monkeypatch.setattr(
        ArtifactRepository, "resolve", lambda *args: (_ for _ in ()).throw(AssertionError("whole snapshot"))
    )
    c = client(rt)
    page = c.get(f"/api/v1/adms/{key}/artifacts?role=declaration&limit=1").json()
    assert page["items"] and not page["complete"]
    item = page["items"][0]
    response = c.get(f"/api/v1/adms/{key}/artifacts/{item['digest']}?revision={page['revision_id']}")
    assert response.status_code == 200
    from awm_adm.engine.artifacts import digest

    assert digest(response.content) == item["digest"]
    assert response.headers["x-adm-revision"] == page["revision_id"]
    assert c.get(f"/api/v1/adms/{key}/knowledge?limit=1").json()["items"]
    assert c.get(f"/api/v1/adms/{key}/artifacts/sha256:" + ("0" * 64)).status_code == 404


def test_console_metadata_and_tab_reads_do_not_resolve_whole_snapshots(app_runtime, monkeypatch):
    from awm_adm.capacity.artifacts import ArtifactRepository

    from .test_application import client

    rt = app_runtime
    key = tank(rt)
    before = rt.store.info(key)
    usage = rt.learning.usage()
    monkeypatch.setattr(ArtifactRepository, "resolve", lambda *args: pytest.fail("Whole snapshot read"))
    with client(rt) as c:
        assert c.get(f"/api/v1/adms/{key}").json() == before
        assert key in {m["id"] for m in c.get("/api/v1/adms").json()["items"]}
        for suffix in ("activity", "capacity", "attachments"):
            response = c.get(f"/api/v1/adms/{key}/{suffix}")
            assert response.status_code == 200, response.text
        all_knowledge = c.get(f"/api/v1/adms/{key}/knowledge?query=&limit=30").json()
        assert all_knowledge["total"] > 0
        assert all_knowledge["items"]
        first = c.get(f"/api/v1/adms/{key}/knowledge?kind=declaration&limit=1").json()
        assert first["revision_id"] == before["revision_id"]
        assert first["next_cursor"] == 1
        second = c.get(
            f"/api/v1/adms/{key}/knowledge?kind=declaration&limit=1&after=1&revision={first['revision_id']}"
        ).json()
        assert second["revision_id"] == first["revision_id"]
        assert second["items"][0]["id"] != first["items"][0]["id"]
    assert rt.store.info(key) == before
    assert rt.learning.usage() == usage


def test_mode_history_is_not_a_queue_and_reuses_exact_artifacts(app_runtime, monkeypatch):
    from awm_adm.capacity.artifacts import ArtifactRepository

    rt = app_runtime
    key = tank(rt)
    before = rt.store.info(key)
    old_revision = before["revision_id"]
    with rt.store.db(key) as db:
        old_count = db.execute("SELECT count(*) FROM model_artifacts").fetchone()[0]
    monkeypatch.setattr(
        ArtifactRepository, "resolve", lambda *args: (_ for _ in ()).throw(AssertionError("whole snapshot"))
    )
    for n in range(1025):
        rt.store.change(key, before["policy_epoch"] + n, mode="forward" if n % 2 == 0 else "backward")
    with rt.store.db(key) as db:
        assert db.execute("SELECT count(*) FROM model_artifacts").fetchone()[0] == old_count
        assert db.execute("SELECT count(*) FROM revisions").fetchone()[0] == 1026
    with rt.store.artifact_view(key, old_revision) as view:
        assert view.page(role="declaration")["items"]
    assert rt.store.info(key)["theory_version"] == before["theory_version"]


def test_usage_is_indexed_pinned_and_does_not_call_provider(app_runtime, monkeypatch):
    from awm_adm.capacity.artifacts import ArtifactRepository

    from .test_application import client

    rt = app_runtime
    key = tank(rt)
    original = rt.learning.usage()
    import json

    from awm_adm.engine.streams import _metadata
    from awm_adm.runtime.protocol import temporal_features, unpack

    package = unpack(rt.store.snapshot(key))
    metadata = json.loads(_metadata(json.loads(package.manifest), temporal_features(package)))
    monkeypatch.setattr(ArtifactRepository, "resolve", lambda *a: pytest.fail("Whole snapshot read"))
    response = client(rt).get(f"/api/v1/adms/{key}/capacity")
    assert response.status_code == 200, response.text
    value = response.json()
    assert value["revision_id"] == rt.store.info(key)["revision_id"]
    assert value["counts"]["declarations"] > 0
    assert value["counts"]["artifacts"] > value["counts"]["declarations"]
    assert value["retained_storage_bytes"] > value["snapshot_payload_bytes"] > 0
    assert value["snapshot_payload_bytes"] == metadata["payload_bytes"]
    assert rt.learning.usage() == original


def test_open_artifact_view_does_not_block_other_model_status(app_runtime):
    from concurrent.futures import ThreadPoolExecutor

    rt = app_runtime
    key = tank(rt)
    other = rt.create("Independent status")["id"]
    with ThreadPoolExecutor(max_workers=1) as pool:
        with rt.store.artifact_view(key) as view:
            item = view.page(role="declaration", limit=1)["items"][0]
            with view.repo.open_blob(item["digest"]) as source:
                assert source.read(1)
                future = pool.submit(rt.store.info, other)
                # The view remains open, as when a download client reads slowly.
                assert future.result(timeout=2)["id"] == other


@pytest.mark.parametrize("delete", [False, True])
def test_artifact_stream_supports_sequential_thread_handoff_and_deletion(app_runtime, delete):
    from concurrent.futures import ThreadPoolExecutor

    from .test_lifecycle import delete_input

    rt = app_runtime
    key = tank(rt)
    with rt.store.artifact_view(key) as view:
        artifact = view.page(role="declaration", limit=1)["items"][0]["digest"]
        revision = view.revision
        expected = view.repo.get(artifact)
    chunks = rt.store.artifact_chunks(key, revision, artifact)
    # Starlette advances sync streams serially, but its pool may use a different
    # worker for the next chunk or final close.
    with ThreadPoolExecutor(max_workers=1) as first, ThreadPoolExecutor(max_workers=1) as second:
        try:
            assert first.submit(next, chunks).result(timeout=2) == expected
            if delete:
                rt.lifecycle.request(key, delete_input(rt, key))
                with pytest.raises(RuntimeFault) as error:
                    second.submit(next, chunks).result(timeout=2)
                assert error.value.code == "gone"
            else:
                assert second.submit(next, chunks, None).result(timeout=2) is None
        finally:
            first.submit(chunks.close).result(timeout=2)
