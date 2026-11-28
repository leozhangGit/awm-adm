import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from awm_adm.capacity.policy import CapacityPolicy, CapacityViolation, check_growth
from awm_adm.capacity.reservations import Reservations
from awm_adm.config import AppConfig
from awm_adm.runtime.protocol import RuntimeFault
from awm_adm.runtime.storage import Store


def test_growth_preserves_over_bound_knowledge_and_checks_new_identities():
    check_growth("entities", ["a", "b"], ["a", "b"], 1)
    check_growth("entities", ["a", "b"], ["a"], 1)
    check_growth("entities", ["a", "b"], [], 1)
    check_growth("entities", ["a", "b"], ["a", "c"], 2)
    check_growth("artifacts", ["old"], ["replacement"], 1)
    with pytest.raises(CapacityViolation) as caught:
        check_growth("entities", ["a", "b"], ["a", "c", "d"], 2, policy_revision="policy")
    assert caught.value.diagnostic | {"required": 3} == caught.value.diagnostic
    assert caught.value.diagnostic["shared"] == 1
    assert caught.value.diagnostic["publication_state"] == "unchanged"
    assert caught.value.diagnostic["provider_call_dispatched"] is None


def test_policy_capture_is_exact_and_large_targets_are_not_prematurely_enabled():
    policy = CapacityPolicy()
    assert CapacityPolicy.restore(json.loads(json.dumps(policy.captured()))) == policy
    altered = policy.captured()
    altered["values"]["entities"] = 64
    with pytest.raises(RuntimeFault, match="digest"):
        CapacityPolicy.restore(altered)
    with patch("awm_adm.capacity.policy.LARGE_PROFILE_VERIFIED", False):
        with pytest.raises(CapacityViolation) as caught:
            CapacityPolicy(entities=65536).require_supported()
    assert caught.value.diagnostic["limiting_layer"] == "verified_profile"
    with pytest.raises(ValueError, match="within"):
        CapacityPolicy(declarations=100, facts=101)


def test_legacy_configuration_captures_true_private_draft_bound():
    config = AppConfig.model_validate({"learning": {"episode": {"private_draft_bytes": 2097152}}})
    assert config.learning.episode.private_draft_bytes == 2097152
    assert config.episode_limits()["private_draft_bytes"] == 262144
    # Historical task schema remains readable without rewriting a captured contract.
    from awm_adm.config import EpisodeLimits

    assert EpisodeLimits(private_draft_bytes=2097152).private_draft_bytes == 2097152


def test_reservations_are_durable_idempotent_and_not_released_on_restart(tmp_path):
    cfg = AppConfig()
    store = Store(tmp_path / "store", cfg.runtime)
    policy = CapacityPolicy()
    r = Reservations(store)
    first = r.acquire("transfer-a", None, "snapshot", 1000, policy)
    assert r.acquire("transfer-a", None, "snapshot", 1000, policy) == first
    with pytest.raises(RuntimeFault, match="different"):
        r.acquire("transfer-a", None, "snapshot", 999, policy)
    store.close()
    store = Store(tmp_path / "store", cfg.runtime)
    try:
        r = Reservations(store)
        assert r.held() == [first]
        r.release("transfer-a")
        assert r.held() == []
        assert r.acquire("transfer-a", None, "snapshot", 1000, policy)["status"] == "released"
    finally:
        store.close()


def test_concurrent_reservations_and_current_free_space_are_bounded(tmp_path):
    store = Store(tmp_path / "store", AppConfig().runtime)
    try:
        r = Reservations(store)
        policy = CapacityPolicy(model_storage_bytes=1048576, installation_storage_bytes=2097152)
        r.acquire("a", None, "snapshot", 1000000, policy)
        with pytest.raises(CapacityViolation) as caught:
            r.acquire("b", None, "snapshot", 1100000, policy)
        assert caught.value.diagnostic["resource"] == "installation_storage_bytes"
        assert len(r.held()) == 1
        with patch(
            "awm_adm.capacity.reservations.shutil.disk_usage", return_value=SimpleNamespace(free=1024)
        ):
            with pytest.raises(CapacityViolation) as caught:
                r.acquire("c", None, "snapshot", 1, policy)
        assert caught.value.diagnostic["limiting_layer"] == "filesystem_free_space"
        assert len(r.held()) == 1
    finally:
        store.close()


def test_staging_bytes_replace_future_reservation_and_survive_restart(tmp_path):
    from awm_adm.capacity.reservations import outstanding

    root = tmp_path / "store"
    store = Store(root, AppConfig().runtime)
    r = Reservations(store)
    r.acquire("upload-one", None, "snapshot", 1_000_000, CapacityPolicy())
    path = root / "staging" / "installation" / "upload-one" / "stream"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"a" * 400_000)
    r.materialized("upload-one", path)
    with store.db() as db:
        assert outstanding(db) == 600_000
    # Same checkpoint cannot consume the reservation twice.
    r.materialized("upload-one", path)
    store.close()
    store = Store(root, AppConfig().runtime)
    try:
        with store.db() as db:
            assert outstanding(db) == 600_000
        with pytest.raises(RuntimeFault, match="not owned"):
            Reservations(store).materialized("upload-one", root / "registry.db")
        Reservations(store).release("upload-one")
        with store.db() as db:
            assert outstanding(db) == 0
        assert path.read_bytes() == b"a" * 400_000
    finally:
        store.close()


def test_gateway_partition_is_not_released_before_acknowledgment(tmp_path):
    from awm_adm.capacity.gateway import synchronize
    from awm_adm.capacity.reservations import gateway_charge

    store = Store(tmp_path / "store", AppConfig().runtime)
    try:
        policy = CapacityPolicy()
        first = synchronize(store, policy, {"revision": 0, "limit": 67_108_864, "allocated": 100_000})
        assert first["available"] and first["limit"] == policy.gateway_allocation
        smaller = policy.model_copy(update={"installation_storage_bytes": 1_073_741_824})
        next_value = synchronize(
            store, smaller, {"revision": first["revision"], "limit": first["limit"], "allocated": 100_000}
        )
        with store.db() as db:
            assert gateway_charge(db) == first["limit"]
        # Lost response: repeated old acknowledgment keeps the old reservation.
        assert (
            synchronize(
                store, smaller, {"revision": first["revision"], "limit": first["limit"], "allocated": 100_000}
            )
            == next_value
        )
        with store.db() as db:
            assert gateway_charge(db) == first["limit"]
        synchronize(
            store,
            smaller,
            {"revision": next_value["revision"], "limit": next_value["limit"], "allocated": 100_000},
        )
        with store.db() as db:
            assert gateway_charge(db) == smaller.gateway_allocation
    finally:
        store.close()


def test_gateway_retained_dispatches_are_not_an_active_queue(tmp_path):
    from cryptography.fernet import Fernet

    from awm_adm.gateway.store import GatewayStore

    vault = GatewayStore(tmp_path / "gateway", Fernet.generate_key())
    try:
        vault.configure_storage({"revision": 1, "limit": 134_217_728, "available": True})
        with vault.db() as db:
            db.execute("BEGIN IMMEDIATE")
            db.executemany(
                "INSERT INTO dispatches(id,digest,status,created) VALUES(?,?,'completed',0)",
                ((str(n), str(n)) for n in range(10001)),
            )
            db.commit()
        assert vault.begin("new", "new") is True
        assert vault.begin("new", "new") is False
        vault.finish("new", {"status": "completed", "usage": None, "text": "synthetic"})
        assert vault.lookup("new")["status"] == "completed"
        assert vault.begin("10000", "10000") is False
        with vault.db() as db:
            assert db.execute("SELECT count(*) FROM dispatches").fetchone()[0] == 10002
            assert db.execute("SELECT count(*) FROM dispatch_storage").fetchone()[0] == 0
    finally:
        vault.close()


def test_indexed_size_measurement_matches_real_stream_metadata():
    from awm_adm.capacity.policy import snapshot_sizes
    from awm_adm.engine import Instance
    from awm_adm.engine.streams import MAGIC, _metadata

    package = Instance().export_snapshot()
    manifest = json.loads(package.manifest)
    count = len(manifest["files"])
    content = sum(e["bytes"] for e in manifest["files"])
    for features in ([], ["temporal-evidence/1"]):
        payload, archive = snapshot_sizes(
            {k: v for k, v in manifest.items() if k != "files"}, content, count, features
        )
        assert payload == content + len(_metadata(manifest, features))
        assert archive == payload + len(MAGIC) + 8 + 41 * count + 32


def test_independent_import_enforces_declared_count_and_byte_capacities(tmp_path):
    from awm_adm.engine import Instance
    from awm_adm.runtime.protocol import pack
    from awm_adm.runtime.service import Runtime

    from .test_application import configuration

    rt = Runtime(configuration(tmp_path / "service"), start_scheduler=False)
    try:
        model = Instance(
            {
                "profile": "finite-v0",
                "declarations": {
                    name: {
                        "kind": "function",
                        "params": {},
                        "returns": {"kind": "bool"},
                        "body": {"op": "literal", "value": True},
                    }
                    for name in ("quota.one", "quota.two")
                },
            }
        )
        snapshot = pack(model.export_snapshot())
        rt.settings._apply(
            rt.settings.values.model_copy(update={"capacity": CapacityPolicy(declarations=1, facts=1)})
        )
        with pytest.raises(CapacityViolation) as failure:
            rt.create("Count refusal", snapshot=snapshot)
        assert failure.value.diagnostic["resource"] == "declarations"
        rt.settings._apply(
            rt.settings.values.model_copy(update={"capacity": CapacityPolicy(snapshot_payload_bytes=1024)})
        )
        with pytest.raises(CapacityViolation) as failure:
            rt.create("Byte refusal", snapshot=snapshot)
        assert failure.value.diagnostic["resource"] == "snapshot_payload_bytes"
        assert not [m for m in rt.store.list() if m["status"] == "ready"]
        assert rt.learning.usage()["calls"] == 0
    finally:
        rt.close()
