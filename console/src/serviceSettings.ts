export type ServiceValues = {
  llm_call: {
    max_input_tokens: number;
    max_output_tokens: number;
    max_duration_ms: number;
  };
  catalog_predicate_limit: number;
  learning_attempts?: number;
  capacity?: { profile: string; [key: string]: string | number };
  model_work?: Record<string, number>;
  local_request?: Record<string, number>;
};
export type ServiceSettingsReply = {
  revision: number;
  values: ServiceValues;
  defaults: ServiceValues;
  work_bounds?: Record<
    string,
    { minimum: number; maximum: number; unit: string }
  >;
  request_bounds?: Record<
    string,
    { minimum: number; maximum: number; unit: string }
  >;
  fixed_bounds?: Record<string, number>;
  capacity_bounds?: Record<
    string,
    { minimum: number; maximum: number; unit: string }
  >;
};
export type SettingsDraft = {
  input: string;
  output: string;
  seconds: string;
  predicates: string;
  attempts?: string;
  capacity?: Record<string, string>;
  model_work?: Record<string, string>;
  local_request?: Record<string, string>;
};
export const capacityLabels: Record<string, string> = {
  entities: "Catalog entities per model",
  scopes: "Catalog time scopes per model",
  declarations: "Accepted declarations per model",
  facts: "Temporal facts per model (part of declarations)",
  language_entries: "Entries per language collection",
  source_identities: "Source identities per model",
  artifacts: "Reachable artifacts per snapshot",
  snapshot_payload_bytes: "Snapshot payload (bytes)",
  snapshot_archive_bytes: "Snapshot archive (bytes)",
  model_storage_bytes: "Retained model storage (bytes)",
  installation_storage_bytes: "Installation storage (bytes)",
  active_work_items: "Active work items per model",
  active_work_bytes: "Active work data per model (bytes)",
};
export const workLabels: Record<string, string> = {
  model_count: "Active models per installation",
  teach_input_bytes:
    "Combined Teach request and clarifications (encoded bytes)",
  teach_messages: "Linked Teach messages, including the first",
  teach_objectives: "Objectives per teaching plan",
  teach_interfaces: "New definitions per objective",
  acquisition_bytes: "Generated definitions per objective (bytes)",
  private_draft_bytes: "Private learning draft (bytes)",
  history_turns: "Prior messages used for interpretation",
  history_bytes: "Prior interpretation context (encoded bytes)",
  attachment_bytes: "Uploaded file (UTF-8 bytes)",
  source_item_bytes: "Source item (UTF-8 bytes)",
  source_batch_bytes: "Source batch content (UTF-8 bytes)",
  source_batch_items: "Items per source batch",
  source_claims: "Claims per extraction",
};
export const requestLabels: Record<string, string> = {
  max_work: "Local request work units",
  max_duration_ms: "Local request timeout (milliseconds)",
  max_states: "Search states per local request",
  max_search_bytes: "Local search memory (bytes)",
};
export function settingsDraft(value: ServiceValues): SettingsDraft {
  return {
    ...(value.model_work
      ? {
          model_work: Object.fromEntries(
            Object.entries(value.model_work).map(([k, v]) => [k, String(v)]),
          ),
        }
      : {}),
    ...(value.local_request
      ? {
          local_request: Object.fromEntries(
            Object.entries(value.local_request).map(([k, v]) => [k, String(v)]),
          ),
        }
      : {}),
    input: String(value.llm_call.max_input_tokens),
    output: String(value.llm_call.max_output_tokens),
    seconds: String(value.llm_call.max_duration_ms / 1000),
    predicates: String(value.catalog_predicate_limit),
    ...(value.learning_attempts !== undefined
      ? { attempts: String(value.learning_attempts) }
      : {}),
    ...(value.capacity
      ? {
          capacity: Object.fromEntries(
            Object.entries(value.capacity).map(([key, v]) => [key, String(v)]),
          ),
        }
      : {}),
  };
}
export function settingsValues(
  draft: SettingsDraft,
  bounds?: ServiceSettingsReply["capacity_bounds"],
  workBounds?: ServiceSettingsReply["work_bounds"],
  requestBounds?: ServiceSettingsReply["request_bounds"],
): ServiceValues {
  const integer = (raw: string, name: string, max: number) => {
    const n = Number(raw);
    if (!raw.trim() || !Number.isSafeInteger(n) || n < 1 || n > max)
      throw new Error(
        `${name} must be a whole number from 1 to ${max.toLocaleString("en-US")}.`,
      );
    return n;
  };
  const seconds = Number(draft.seconds);
  const ms = Math.round(seconds * 1000);
  if (
    !draft.seconds.trim() ||
    !Number.isFinite(seconds) ||
    ms < 1 ||
    ms > 600000 ||
    Math.abs(seconds * 1000 - ms) > 0.000001
  )
    throw new Error(
      "Provider timeout must be from 0.001 to 600 seconds, with at most three decimal places.",
    );
  const result: ServiceValues = {
    llm_call: {
      max_input_tokens: integer(
        draft.input,
        "Input reservation ceiling",
        1050000,
      ),
      max_output_tokens: integer(draft.output, "Output token ceiling", 100000),
      max_duration_ms: ms,
    },
    catalog_predicate_limit: integer(draft.predicates, "Predicate cap", 65536),
  };
  if (draft.attempts !== undefined) {
    const ceiling = Math.min(
      100,
      Math.floor(10000000 / result.llm_call.max_input_tokens),
      Math.floor(10000000 / result.llm_call.max_output_tokens),
      Math.floor((86400000 - 60000) / (60000 + ms)),
    );
    result.learning_attempts = integer(
      draft.attempts,
      "Learning attempts with these per-call limits",
      ceiling,
    );
  }
  if (draft.capacity) {
    const capacity: NonNullable<ServiceValues["capacity"]> = {
      profile: draft.capacity.profile,
    };
    for (const [key, label] of Object.entries(capacityLabels)) {
      const bound = bounds?.[key];
      const n = integer(
        draft.capacity[key],
        label,
        bound?.maximum ?? Number.MAX_SAFE_INTEGER,
      );
      if (bound && n < bound.minimum)
        throw new Error(`${label} must be at least ${bound.minimum}.`);
      capacity[key] = n;
    }
    capacity.predicates = result.catalog_predicate_limit;
    if (Number(capacity.facts) > Number(capacity.declarations))
      throw new Error("Facts count within the total declaration limit.");
    if (
      Number(capacity.snapshot_payload_bytes) >
      Number(capacity.snapshot_archive_bytes)
    )
      throw new Error("Snapshot payload cannot exceed its archive limit.");
    if (
      Number(capacity.model_storage_bytes) >
      Number(capacity.installation_storage_bytes)
    )
      throw new Error("Model storage cannot exceed installation storage.");
    result.capacity = capacity;
  }
  for (const [field, labels, fieldBounds] of [
    ["model_work", workLabels, workBounds],
    ["local_request", requestLabels, requestBounds],
  ] as const) {
    if (!draft[field]) continue;
    const values: Record<string, number> = {};
    for (const [key, label] of Object.entries(labels)) {
      const bound = fieldBounds?.[key];
      const n = integer(
        draft[field]![key],
        label,
        bound?.maximum ?? Number.MAX_SAFE_INTEGER,
      );
      if (bound && n < bound.minimum)
        throw new Error(`${label} must be at least ${bound.minimum}.`);
      values[key] = n;
    }
    result[field] = values;
  }
  if (
    result.model_work &&
    result.model_work.source_item_bytes > result.model_work.source_batch_bytes
  )
    throw new Error("Source item size cannot exceed the batch size.");
  return result;
}
