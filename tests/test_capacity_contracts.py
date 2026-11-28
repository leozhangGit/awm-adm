"""Independent public defaults and structural limits agree across every entry point."""

import tomllib
from pathlib import Path

from awm_adm.capacity.policy import CapacityPolicy
from awm_adm.config import AppConfig
from awm_adm.engine.streams import MAX_ARCHIVE, MAX_PAYLOAD
from awm_adm.engine.structural import MAX_ENTRIES, MAX_INVENTORY


def test_verified_capacity_defaults_and_structural_readers_agree():
    policy = CapacityPolicy().require_supported()
    for name in (
        "predicates",
        "entities",
        "scopes",
        "declarations",
        "facts",
        "language_entries",
        "source_identities",
    ):
        assert getattr(policy, name) == 65_536
        assert CapacityPolicy.supported_bounds()[name]["maximum"] == 65_536
    assert policy.artifacts == MAX_INVENTORY == 524_288
    assert policy.declarations == MAX_ENTRIES == 65_536
    assert policy.snapshot_payload_bytes == MAX_PAYLOAD == 2_147_483_648
    assert policy.snapshot_archive_bytes == MAX_ARCHIVE == 2_415_919_104
    assert policy.model_storage_bytes == 17_179_869_184
    assert policy.installation_storage_bytes == 68_719_476_736
    for path in (Path("config/default.toml"), Path("deploy/config.toml")):
        config = AppConfig.model_validate(tomllib.loads(path.read_text()))
        assert config.runtime.instance_storage_bytes == policy.model_storage_bytes
        assert config.runtime.installation_storage_bytes == policy.installation_storage_bytes
        assert config.sources.projection_entities == policy.entities
        assert config.sources.projection_intervals == policy.scopes
        assert config.sources.projection_facts == policy.facts
        assert config.sources.catalog_predicate_limit == policy.predicates
        assert config.llm.call.max_input_tokens == 256_000
        assert config.llm.call.max_output_tokens == 32_768
        assert config.llm.call.max_duration_ms == 360_000
        assert config.request.max_work == 1_000_000
        assert config.request.max_duration_ms == 10_000
