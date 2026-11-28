import pytest

from awm_adm.capacity.registries import resolve
from awm_adm.engine import Budget, admit
from awm_adm.engine.data import encode
from awm_adm.engine.errors import InvalidIR
from awm_adm.language.models import Vocabulary
from awm_adm.language.parser import Clarify, catalog
from awm_adm.language.parser import resolve as resolve_symbol

from .test_application import app_runtime as app_runtime
from .test_large_artifact_views import model


def test_large_language_context_is_bounded_explicit_and_replayable():
    accepted = admit(model(8192), budget=Budget(100_000_000, 60)).model
    metadata = Vocabulary(
        aliases={f"label{i:05d}": [f"sample.flag{i:05d}"] for i in range(8192)}
    ).model_dump()
    selected = catalog(accepted, metadata, Budget(100_000_000, 60), utterance="sample.flag08000")
    assert "sample.flag08000" in selected["declarations"]
    assert len(selected["declarations"]) <= 256
    assert selected["selection"]["available_count"] == 8192
    assert selected["selection"]["complete"] is False
    assert len(encode(selected)) <= 262144
    repeated = catalog(
        accepted, selected["vocabulary"], Budget(100_000_000, 60), selection=selected["selection"]
    )
    assert repeated == selected
    absent = next(s for s in accepted.index if s not in selected["declarations"])
    with pytest.raises(Clarify) as failure:
        resolve_symbol(absent, selected, {"function"})
    assert failure.value.status == "needs_clarification"
    with pytest.raises(InvalidIR):
        catalog(
            accepted,
            metadata,
            Budget(),
            selection=selected["selection"] | {"theory_root": "sha256:" + "0" * 64},
        )


def test_checked_large_vocabulary_uses_owned_output_without_truncation(app_runtime):
    rt = app_runtime
    key = rt.create("Metadata")["id"]
    # Module aliases work with the empty model only after a small real model is installed.
    from .test_application import tank

    key = tank(rt)
    metadata = Vocabulary(aliases={f"label{i:05d}": ["tanks"] for i in range(20000)}).model_dump()
    output = rt.language._compute(
        key,
        rt.store.info(key)["revision_id"],
        metadata,
        "language_reconcile_vocabulary",
        limits={**rt.limits(), "max_work": 100_000_000, "max_duration_ms": 120000},
    )
    with rt.store.db(key) as db:
        assert output["checked_vocabulary"]["profile"] == "adm-registry-reference/1"
        retained = resolve(db, output["checked_vocabulary"])
    assert retained == metadata
    assert output["vocabulary_omission_count"] == 0
    # This private checked value has not silently installed a new generation.
    assert rt.language.vocabulary(key)["generation"] == 0
    assert rt.learning.usage()["calls"] == 0
