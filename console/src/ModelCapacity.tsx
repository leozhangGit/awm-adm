import { useEffect, useState } from "react";
import { api } from "./api.ts";
import { Notice } from "./components.tsx";

type Usage = {
  revision_id: string;
  measured_at: number;
  counts: Record<string, number>;
  snapshot_payload_bytes: number;
  retained_storage_bytes: number;
  reserved_future_bytes: number;
  note: string;
};
export function ModelCapacity({
  id,
  revision,
}: {
  id: string;
  revision: string;
}) {
  const [open, setOpen] = useState(false);
  const [usage, setUsage] = useState<Usage | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    if (!open) return;
    const abort = new AbortController();
    setUsage(null);
    setError("");
    api<Usage>(`/adms/${id}/capacity`, { signal: abort.signal })
      .then((value) => {
        if (!abort.signal.aborted) setUsage(value);
      })
      .catch((e) => {
        if (!abort.signal.aborted) setError(e.message);
      });
    return () => abort.abort();
  }, [id, revision, open]);
  return (
    <details onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary>Model capacity</summary>
      {error && <Notice error>{error}</Notice>}
      {open && !usage && !error && (
        <p role="status">Measuring retained capacity…</p>
      )}
      {usage && (
        <>
          <p>Measured {new Date(usage.measured_at * 1000).toLocaleString()}.</p>
          <dl>
            {Object.entries(usage.counts).map(([name, count]) => (
              <div key={name}>
                <dt>{name.replaceAll("_", " ")}</dt>
                <dd>{count.toLocaleString()}</dd>
              </div>
            ))}
          </dl>
          <p>
            Snapshot payload: {usage.snapshot_payload_bytes.toLocaleString()}{" "}
            bytes. Retained storage:{" "}
            {usage.retained_storage_bytes.toLocaleString()} bytes. Reserved
            future writes: {usage.reserved_future_bytes.toLocaleString()} bytes.
          </p>
          <p className="footnote">{usage.note}</p>
        </>
      )}
    </details>
  );
}
