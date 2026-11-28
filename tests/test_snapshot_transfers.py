import hashlib
import io

import pytest

from awm_adm.capacity.transfers import CHUNK
from awm_adm.engine.streams import write
from awm_adm.runtime.protocol import RuntimeFault, unpack
from awm_adm.runtime.service import Runtime

from .test_application import app_runtime as app_runtime
from .test_application import client, configuration


def export(rt, key):
    body = {
        "idempotency_key": "export",
        "kind": "export",
        "adm_id": key,
        "revision_id": rt.store.info(key)["revision_id"],
    }
    item = rt.transfers.create(body)
    assert rt.transfers.create(body) == item
    assert rt.transfers.tick()
    item = rt.transfers.get(item["id"])
    assert item["status"] == "completed", item
    data, total, checksum = rt.transfers.download(item["id"])
    assert len(data) == total and "sha256:" + hashlib.sha256(data).hexdigest() == checksum
    return item, data


def upload(rt, data, *, digest=None):
    item = rt.transfers.create(
        {
            "idempotency_key": "import",
            "kind": "import",
            "name": "Independent copy",
            "bytes": len(data),
            "digest": digest or "sha256:" + hashlib.sha256(data).hexdigest(),
        }
    )
    for offset in range(0, len(data), CHUNK):
        after = rt.transfers.append(item["id"], offset, data[offset : offset + CHUNK])
        assert rt.transfers.append(item["id"], offset, data[offset : offset + CHUNK]) == after
    rt.transfers.complete(item["id"])
    return item


def test_transfer_roundtrip_is_independent_and_makes_no_provider_call(app_runtime):
    rt = app_runtime
    key = rt.create("Original")["id"]
    before = rt.learning.usage()
    exported, data = export(rt, key)
    item = upload(rt, data)
    assert rt.transfers.tick()
    result = rt.transfers.get(item["id"])
    assert result["status"] == "completed", result
    cloned = result["result"]
    assert cloned["id"] != key and cloned["mode"] == "backward"
    assert cloned["theory_version"] == rt.store.info(key)["theory_version"]
    assert cloned["support_root"] == rt.store.info(key)["support_root"]
    assert rt.learning.usage() == before
    rt.transfers.cancel(exported["id"])
    with pytest.raises(RuntimeFault, match="released"):
        rt.transfers.download(exported["id"])


def test_bad_digest_or_incomplete_upload_never_activates_destination(app_runtime):
    rt = app_runtime
    key = rt.create("Original")["id"]
    _, data = export(rt, key)
    item = upload(rt, data, digest="sha256:" + "0" * 64)
    assert rt.transfers.tick()
    assert rt.transfers.get(item["id"])["status"] == "failed"
    assert [m["id"] for m in rt.store.list() if m["status"] == "ready"] == [key]


def test_upload_restarts_with_committed_progress_and_rejects_changed_chunk(tmp_path):
    config = configuration(tmp_path / "service")
    rt = Runtime(config, start_scheduler=False)
    key = rt.create("Original")["id"]
    output = io.BytesIO()
    write(unpack(rt.store.snapshot(key)), output)
    data = output.getvalue()
    item = rt.transfers.create(
        {
            "idempotency_key": "resume",
            "kind": "import",
            "name": "Copy",
            "bytes": len(data),
            "digest": "sha256:" + hashlib.sha256(data).hexdigest(),
        }
    )
    rt.transfers.append(item["id"], 0, data[:100])
    with pytest.raises(RuntimeFault, match="incomplete"):
        rt.transfers.complete(item["id"])
    rt.close()
    rt = Runtime(config, start_scheduler=False)
    try:
        assert rt.transfers.get(item["id"])["received_bytes"] == 100
        with pytest.raises(RuntimeFault, match="differs"):
            rt.transfers.append(item["id"], 0, b"x" * 100)
        rt.transfers.append(item["id"], 100, data[100:])
        rt.transfers.complete(item["id"])
        assert rt.transfers.tick()
        assert rt.transfers.get(item["id"])["status"] == "completed"
    finally:
        rt.close()


def test_transfer_api_uses_bounded_chunk_routes(app_runtime):
    rt = app_runtime
    key = rt.create("HTTP source")["id"]
    with client(rt) as http:
        response = http.post(
            "/api/v1/snapshot-transfers",
            json={
                "idempotency_key": "api-export",
                "kind": "export",
                "adm_id": key,
                "revision_id": rt.store.info(key)["revision_id"],
            },
        )
        assert response.status_code == 202, response.text
        uid = response.json()["id"]
        assert rt.transfers.tick()
        assert http.get(f"/api/v1/snapshot-transfers/{uid}").json()["status"] == "completed"
        chunk = http.get(f"/api/v1/snapshot-transfers/{uid}/bytes")
        assert chunk.status_code == 200 and chunk.headers["content-type"] == "application/octet-stream"
        assert len(chunk.content) == int(chunk.headers["x-adm-total-bytes"])
        downloaded = http.get(f"/api/v1/snapshot-transfers/{uid}/download")
        assert downloaded.content == chunk.content
        assert int(downloaded.headers["content-length"]) == len(chunk.content)
        assert http.get("/api/v1/snapshot-transfers?limit=1").json()["items"][0]["id"] == uid
        # Browsers may stream without allocating the full file to pre-hash it.
        # The archive's own closure/digests and the actual full checksum remain checked.
        created = http.post(
            "/api/v1/snapshot-transfers",
            json={
                "idempotency_key": "browser-import",
                "kind": "import",
                "name": "Stream copy",
                "bytes": len(downloaded.content),
            },
        ).json()
        target = created["id"]
        assert (
            http.put(
                f"/api/v1/snapshot-transfers/{target}/bytes?offset=0",
                content=downloaded.content,
                headers={"content-type": "application/octet-stream"},
            ).status_code
            == 200
        )
        assert http.post(f"/api/v1/snapshot-transfers/{target}/complete").status_code == 202
        assert rt.transfers.tick()
        result = http.get(f"/api/v1/snapshot-transfers/{target}").json()
        assert result["status"] == "completed"
        assert result["digest"] == downloaded.headers["etag"].strip('"')
        copied = result["result"]["id"]
        assert copied != key
        assert http.delete(f"/api/v1/snapshot-transfers/{target}").status_code == 200
        assert rt.store.info(copied)["status"] == "ready"
        assert rt.learning.usage()["calls"] == 0


def test_binary_upload_keeps_access_media_type_and_chunk_bounds(app_runtime):
    with client(app_runtime) as http:
        item = http.post(
            "/api/v1/snapshot-transfers",
            json={
                "idempotency_key": "binary-boundary",
                "kind": "import",
                "name": "Private upload",
                "bytes": CHUNK + 1,
            },
        ).json()
        path = f"/api/v1/snapshot-transfers/{item['id']}/bytes?offset=0"
        assert http.put(path, content=b"x", headers={"content-type": "application/json"}).status_code == 415
        assert (
            http.put(
                path, content=b"x" * (CHUNK + 1), headers={"content-type": "application/octet-stream"}
            ).status_code
            == 413
        )
        assert (
            http.put(
                path,
                content=b"x",
                headers={"content-type": "application/octet-stream", "origin": "https://untrusted.example"},
            ).status_code
            == 403
        )
        assert (
            http.post(
                "/api/v1/adms", content=b"x", headers={"content-type": "application/octet-stream"}
            ).status_code
            == 415
        )
        assert app_runtime.transfers.get(item["id"])["received_bytes"] == 0


def test_deletion_erases_owned_transfer_files_and_keeps_independent_copy(app_runtime):
    from .test_lifecycle import delete_input, finish

    rt = app_runtime
    key = rt.create("Transfer deletion")["id"]
    exported, data = export(rt, key)
    imported = upload(rt, data)
    rt.transfers.tick()
    copied = rt.transfers.get(imported["id"])["result"]["id"]
    with rt.store.db() as db:
        path = rt.transfers.path(rt.transfers._get(db, exported["id"]))
    assert path.is_file()
    op = rt.lifecycle.request(key, delete_input(rt, key))["operation_id"]
    finish(rt, op)
    assert not path.exists()
    assert rt.transfers.get(exported["id"])["retained"] is False
    assert rt.store.info(copied)["status"] == "ready"
    assert rt.transfers.get(imported["id"])["status"] == "completed"
    # Deleting the copy separately removes its retained uploaded original too.
    op = rt.lifecycle.request(copied, delete_input(rt, copied))["operation_id"]
    finish(rt, op)
    assert rt.transfers.get(imported["id"])["retained"] is False
    rt.transfers.cancel(exported["id"])  # Idempotent after its input was redacted.
