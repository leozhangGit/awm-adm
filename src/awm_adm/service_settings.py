"""Durable installation limits; changes never reinterpret captured work or knowledge."""

from pydantic import Field

from .capacity.policy import CapacityPolicy
from .contracts import ClosedModel, RequestLimits
from .llm_limits import CallPolicy, learning_attempt_ceiling
from .runtime.protocol import RuntimeFault, dumps, loads
from .temporal_evidence.capacity import PREDICATES
from .work_limits import WorkPolicy


class SettingsValues(ClosedModel):
    llm_call: CallPolicy = Field(default_factory=CallPolicy)
    catalog_predicate_limit: int = Field(default=PREDICATES, ge=1, le=PREDICATES, strict=True)
    capacity: CapacityPolicy | None = None
    model_work: WorkPolicy | None = None
    local_request: RequestLimits | None = None
    learning_attempts: int | None = Field(default=None, ge=1, le=100, strict=True)


class SettingsUpdate(ClosedModel):
    expected_revision: int = Field(ge=0, strict=True)
    values: SettingsValues


class ServiceSettings:
    def __init__(self, runtime):
        self.rt, self.store = runtime, runtime.store
        capacity = runtime.config.capacity or CapacityPolicy(
            predicates=runtime.config.sources.catalog_predicate_limit,
            entities=runtime.config.sources.projection_entities,
            scopes=runtime.config.sources.projection_intervals,
            facts=runtime.config.sources.projection_facts,
            active_work_items=runtime.config.runtime.queue_items_per_adm,
            active_work_bytes=runtime.config.runtime.queue_bytes_per_adm,
            model_storage_bytes=runtime.config.runtime.instance_storage_bytes,
            installation_storage_bytes=runtime.config.runtime.installation_storage_bytes,
        )
        self.defaults = SettingsValues(
            llm_call=runtime.config.llm.call,
            catalog_predicate_limit=capacity.predicates,
            capacity=capacity,
            model_work=WorkPolicy(
                model_count=runtime.config.runtime.max_adms,
                private_draft_bytes=min(runtime.config.learning.episode.private_draft_bytes, 262144),
                source_item_bytes=runtime.config.sources.item_bytes,
                source_batch_bytes=runtime.config.sources.batch_bytes,
                source_batch_items=runtime.config.sources.batch_items,
                source_claims=min(runtime.config.sources.max_claims_per_item, 100),
            ),
            local_request=runtime.config.request,
            learning_attempts=runtime.config.learning.episode.max_calls,
        )
        with self.store.lock, self.store.db() as db:
            row = db.execute("SELECT revision,body FROM service_settings WHERE id=1").fetchone()
            self.revision = row["revision"]
            self.has_override = row["body"] is not None
            self.values = SettingsValues.model_validate(loads(row["body"])) if row["body"] else self.defaults
            self.values = self.values.model_copy(
                update={
                    "model_work": self.values.model_work or self.defaults.model_work,
                    "local_request": self.values.local_request or self.defaults.local_request,
                    "learning_attempts": self.values.learning_attempts or self.defaults.learning_attempts,
                }
            )
            if self.values.capacity is None:
                self.values = self.values.model_copy(
                    update={
                        "capacity": self.defaults.capacity.model_copy(
                            update={"predicates": self.values.catalog_predicate_limit}
                        )
                    }
                )
            if self.values.capacity.predicates != self.values.catalog_predicate_limit:
                raise RuntimeFault("corrupt_store", "Stored predicate capacity settings disagree")
            self._validate(self.values)
            self._apply(self.values)

    def _validate(self, values):
        config = self.rt.config.model_dump()
        config["llm"]["call"] = values.llm_call.model_dump()
        config["sources"]["catalog_predicate_limit"] = values.catalog_predicate_limit
        values.capacity.require_supported()
        if values.model_work.source_item_bytes > values.model_work.source_batch_bytes:
            raise ValueError("A source item cannot exceed its batch byte limit")
        config["request"] = values.local_request.model_dump()
        ceiling = learning_attempt_ceiling(values.llm_call.limits())
        if values.learning_attempts > ceiling:
            raise RuntimeFault(
                "invalid_settings",
                f"Learning attempts must be at most {ceiling} with these per-call limits; "
                "the learning episode must fit its token and duration envelope.",
            )
        config["learning"]["episode"]["max_calls"] = values.learning_attempts
        config["learning"]["episode"]["no_progress_attempts"] = min(
            config["learning"]["episode"]["no_progress_attempts"], values.learning_attempts
        )
        type(self.rt.config).model_validate(config)

    def _apply(self, values):
        # Replace one immutable policy; startup config and captured work stay intact.
        self.values = values
        self.store.capacity_policy = values.capacity
        self.store.limits = self.store.limits.model_copy(
            update={
                "instance_storage_bytes": values.capacity.model_storage_bytes,
                "installation_storage_bytes": values.capacity.installation_storage_bytes,
                "queue_items_per_adm": values.capacity.active_work_items,
                "queue_bytes_per_adm": values.capacity.active_work_bytes,
                "max_adms": values.model_work.model_count,
            }
        )

    @property
    def call(self):
        return self.values.llm_call

    @property
    def sources(self):
        value = self.values.model_work
        return self.rt.config.sources.model_copy(
            update={
                "item_bytes": value.source_item_bytes,
                "batch_bytes": value.source_batch_bytes,
                "batch_items": value.source_batch_items,
                "max_claims_per_item": value.source_claims,
            }
        )

    @property
    def episode(self):
        return self.rt.config.learning.episode.model_copy(
            update={
                "private_draft_bytes": self.values.model_work.private_draft_bytes,
                "max_calls": self.values.learning_attempts,
                "no_progress_attempts": min(
                    self.rt.config.learning.episode.no_progress_attempts, self.values.learning_attempts
                ),
            }
        )

    def get(self):
        with self.store.lock:
            return {
                "revision": self.revision,
                "values": self.values.model_dump(),
                "defaults": self.defaults.model_dump(),
                "learning_attempt_bounds": {
                    "minimum": 1,
                    "maximum": learning_attempt_ceiling(self.values.llm_call.limits()),
                    "unit": "calls per learning objective",
                },
                "capacity_bounds": CapacityPolicy.supported_bounds(),
                "work_bounds": WorkPolicy.bounds(),
                "request_bounds": {
                    key: {
                        "minimum": value["minimum"],
                        "maximum": value["maximum"],
                        "unit": "milliseconds"
                        if key.endswith("ms")
                        else "bytes"
                        if key.endswith("bytes")
                        else "items",
                    }
                    for key, value in RequestLimits.model_json_schema()["properties"].items()
                },
                "fixed_bounds": {
                    "carrier_values": 65536,
                    "syntax_nodes_per_leaf": 20000,
                    "syntax_depth": 64,
                    "artifact_bytes": 2000000,
                    "draft_evidence_bytes": 32768,
                    "maintenance_work": 100000000,
                    "maintenance_ms": 900000,
                    "objectives_per_plan": 4,
                    "interfaces_per_objective": 32,
                    "source_mapping_addresses": 4096,
                    "source_mapping_predicates": 32,
                    "source_mapping_entities": 128,
                    "source_mapping_scopes": 256,
                    "provider_prerequisite_declarations": 256,
                },
            }

    def update(self, source):
        command = SettingsUpdate.model_validate(source)
        with self.store.lock:
            capacity = command.values.capacity or self.values.capacity
            # Existing clients round-trip settings then change only this field.
            # It remains the wire authority for predicates; normalize its mirror
            # before CAS/replay comparison. There is only one effective limit.
            values = command.values.model_copy(
                update={
                    "capacity": capacity.model_copy(
                        update={"predicates": command.values.catalog_predicate_limit}
                    ),
                    "model_work": command.values.model_work or self.values.model_work,
                    "local_request": command.values.local_request or self.values.local_request,
                    "learning_attempts": command.values.learning_attempts or self.values.learning_attempts,
                }
            )
            command = command.model_copy(update={"values": values})
            if command.expected_revision != self.revision:
                if command.values == self.values:  # An identical lost-response replay.
                    return self.get()
                raise RuntimeFault("settings_conflict", "Settings changed; reload before saving")
            try:
                self._validate(command.values)
            except ValueError as error:
                raise RuntimeFault("invalid_settings", "Settings exceed supported workflow bounds") from error
            if self.has_override and command.values == self.values:
                return self.get()
            with self.store.db() as db, self.store.transaction(db):
                db.execute(
                    "UPDATE service_settings SET revision=revision+1,body=? WHERE id=1",
                    (dumps(command.values.model_dump()),),
                )
            self.revision += 1
            self.has_override = True
            self._apply(command.values)
            return self.get()
