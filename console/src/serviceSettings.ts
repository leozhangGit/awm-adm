export type ServiceValues = {
  llm_call: {
    max_input_tokens: number;
    max_output_tokens: number;
    max_duration_ms: number;
  };
  catalog_predicate_limit: number;
  capacity?: { profile: string; [key: string]: string | number };
};
export type ServiceSettingsReply = {
  revision: number;
  values: ServiceValues;
  defaults: ServiceValues;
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
  capacity?: Record<string, string>;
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
export function settingsDraft(value: ServiceValues): SettingsDraft {
  return {
    input: String(value.llm_call.max_input_tokens),
    output: String(value.llm_call.max_output_tokens),
    seconds: String(value.llm_call.max_duration_ms / 1000),
    predicates: String(value.catalog_predicate_limit),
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
  return result;
}
