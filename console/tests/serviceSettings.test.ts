import test from "node:test";
import assert from "node:assert/strict";
import { settingsDraft, settingsValues } from "../src/serviceSettings.ts";

const defaults = {
  llm_call: {
    max_input_tokens: 256000,
    max_output_tokens: 32768,
    max_duration_ms: 360000,
  },
  catalog_predicate_limit: 65536,
};
test("settings preserve exact ceilings and convert timeout units", () => {
  assert.equal(settingsDraft(defaults).seconds, "360");
  assert.deepEqual(settingsValues(settingsDraft(defaults)), defaults);
  const low = {
    llm_call: {
      max_input_tokens: 1,
      max_output_tokens: 1,
      max_duration_ms: 1001,
    },
    catalog_predicate_limit: 1,
  };
  assert.deepEqual(settingsValues(settingsDraft(low)), low);
});
test("invalid or out-of-range edits cannot become a save request", () => {
  const original = settingsDraft(defaults);
  for (const input of ["", " ", "0", "-1", "1.5", "1050001", "NaN", "Infinity"])
    assert.throws(() => settingsValues({ ...original, input }));
  for (const seconds of ["", "0", "601", "0.0001", "1.00001", "NaN"])
    assert.throws(() => settingsValues({ ...original, seconds }));
  assert.throws(() => settingsValues({ ...original, output: "100001" }));
  assert.throws(() => settingsValues({ ...original, predicates: "65537" }));
  assert.equal(
    settingsValues({ ...original, seconds: "0.001" }).llm_call.max_duration_ms,
    1,
  );
  assert.deepEqual(original, settingsDraft(defaults));
});

test("capacity edits preserve exact byte settings and enforce hierarchy", () => {
  const capacity = {
    profile: "adm-capacity-policy/1",
    predicates: 65536,
    entities: 128,
    scopes: 256,
    declarations: 65536,
    facts: 4096,
    language_entries: 128,
    source_identities: 100,
    artifacts: 4096,
    snapshot_payload_bytes: 32000000,
    snapshot_archive_bytes: 34000000,
    model_storage_bytes: 536870912,
    installation_storage_bytes: 5368709120,
    active_work_items: 1000,
    active_work_bytes: 67108864,
  };
  const original = settingsDraft({ ...defaults, capacity });
  assert.deepEqual(settingsValues(original).capacity, capacity);
  assert.equal(
    settingsValues({ ...original, predicates: "512" }).capacity?.predicates,
    512,
  );
  assert.throws(() =>
    settingsValues({
      ...original,
      capacity: { ...original.capacity!, facts: "65537" },
    }),
  );
  assert.throws(() =>
    settingsValues({
      ...original,
      capacity: { ...original.capacity!, model_storage_bytes: "9000000000" },
    }),
  );
  assert.throws(() =>
    settingsValues(original, {
      entities: { minimum: 1, maximum: 100, unit: "items" },
    }),
  );
  assert.deepEqual(settingsDraft({ ...defaults, capacity }), original);
});

test("working and compute settings round trip without losing untouched limits", () => {
  const model_work = {
    model_count: 10,
    teach_input_bytes: 131072,
    teach_messages: 8,
    teach_objectives: 4,
    teach_interfaces: 32,
    acquisition_bytes: 131072,
    private_draft_bytes: 262144,
    history_turns: 6,
    history_bytes: 16384,
    attachment_bytes: 262144,
    source_item_bytes: 262144,
    source_batch_bytes: 2097152,
    source_batch_items: 100,
    source_claims: 100,
  };
  const local_request = {
    max_work: 5000000,
    max_duration_ms: 30000,
    max_states: 100000,
    max_search_bytes: 16777216,
  };
  const values = { ...defaults, model_work, local_request };
  const draft = settingsDraft(values);
  const bounds = {
    teach_input_bytes: { minimum: 1024, maximum: 131072, unit: "bytes" },
    teach_messages: { minimum: 1, maximum: 8, unit: "items" },
  };
  assert.deepEqual(settingsValues(draft, undefined, bounds), values);
  for (const teach_input_bytes of ["1023", "131073", "", "1.5"])
    assert.throws(() =>
      settingsValues(
        { ...draft, model_work: { ...draft.model_work, teach_input_bytes } },
        undefined,
        bounds,
      ),
    );
  assert.throws(() =>
    settingsValues(
      { ...draft, model_work: { ...draft.model_work, teach_messages: "9" } },
      undefined,
      bounds,
    ),
  );
  assert.throws(() =>
    settingsValues(
      {
        ...draft,
        model_work: { ...draft.model_work, source_batch_bytes: "1024" },
      },
      undefined,
      bounds,
    ),
  );
  assert.deepEqual(settingsDraft(values), draft);
});

test("learning attempts round trip and derive compatible episode envelopes", () => {
  const values = { ...defaults, learning_attempts: 8 };
  const draft = settingsDraft(values);
  assert.equal(draft.attempts, "8");
  assert.deepEqual(settingsValues(draft), values);
  assert.equal(
    settingsValues({ ...draft, attempts: "39" }).learning_attempts,
    39,
  );
  for (const attempts of ["", "0", "-1", "1.5", "40", "101", "NaN"]) {
    assert.throws(() => settingsValues({ ...draft, attempts }));
  }
  assert.throws(() =>
    settingsValues({ ...draft, input: "1050000", attempts: "10" }),
  );
  assert.equal(
    settingsValues({ ...draft, input: "1050000", attempts: "9" })
      .learning_attempts,
    9,
  );
  assert.deepEqual(settingsDraft(values), draft);
});
