import { useEffect, useState } from "react";
import { api } from "./api.ts";
import { Notice } from "./components.tsx";
import { downloadTransfer, transferPath } from "./snapshots.ts";
import type { Transfer } from "./snapshots.ts";

export function SnapshotTransfers() {
  const [page, setPage] = useState(0),
    [revision, setRevision] = useState(0);
  const [data, setData] = useState<{ items: Transfer[]; total: number } | null>(
    null,
  );
  const [error, setError] = useState(""),
    [busy, setBusy] = useState(false);
  useEffect(() => {
    const abort = new AbortController();
    const refresh = () =>
      api<{ items: Transfer[]; total: number }>(
        `/snapshot-transfers?page=${page}&limit=10`,
        { signal: abort.signal },
      )
        .then((value) => {
          setData(value);
          setError("");
        })
        .catch((e) => {
          if (!abort.signal.aborted) setError(e.message);
        });
    void refresh();
    const timer = setInterval(() => void refresh(), 5000);
    return () => {
      abort.abort();
      clearInterval(timer);
    };
  }, [page, revision]);
  async function release(item: Transfer) {
    setBusy(true);
    try {
      await api(transferPath(item.id), { method: "DELETE" });
      setRevision((n) => n + 1);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className="panel">
      <h2>Snapshot transfers</h2>
      <p className="muted">
        Imports and exports are checked locally. Releasing temporary files keeps
        model knowledge and the transfer receipt.
      </p>
      {error && <Notice error>{error}</Notice>}
      {!data ? (
        <p>Loading transfers…</p>
      ) : !data.items.length ? (
        <p>No snapshot transfers.</p>
      ) : (
        <>
          <div
            className="table-scroll"
            tabIndex={0}
            role="region"
            aria-label="Snapshot transfers"
          >
            <table className="work-table">
              <thead>
                <tr>
                  <th>Transfer</th>
                  <th>Status</th>
                  <th>Progress</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {data.items.map((item) => (
                  <tr key={item.id}>
                    <th scope="row">
                      {item.kind}
                      <small className="muted"> {item.id.slice(9, 17)}</small>
                    </th>
                    <td>
                      {item.status}
                      {item.error && <small> · {item.error}</small>}
                    </td>
                    <td>
                      {item.bytes
                        ? `${(item.received_bytes / 1048576).toFixed(1)} / ${(item.bytes / 1048576).toFixed(1)} MiB`
                        : "Preparing"}
                    </td>
                    <td>
                      {item.retained !== false && (
                        <>
                          {item.kind === "export" &&
                            item.status === "completed" && (
                              <button onClick={() => downloadTransfer(item)}>
                                Download
                              </button>
                            )}
                          <button
                            disabled={busy}
                            onClick={() => void release(item)}
                          >
                            {["uploading", "queued", "running"].includes(
                              item.status,
                            )
                              ? "Cancel transfer"
                              : "Release files"}
                          </button>
                        </>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="actions">
            <button disabled={page === 0} onClick={() => setPage(page - 1)}>
              Previous
            </button>
            <span>
              Page {page + 1} of {Math.max(1, Math.ceil(data.total / 10))}
            </span>
            <button
              disabled={(page + 1) * 10 >= data.total}
              onClick={() => setPage(page + 1)}
            >
              Next
            </button>
          </div>
        </>
      )}
    </section>
  );
}
