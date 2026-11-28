import { api } from "./api.ts";
import type { Adm } from "./types.ts";

export type Transfer = {
  id: string;
  status: string;
  bytes: number | null;
  digest: string | null;
  received_bytes: number;
  result: Adm | null;
  error: string | null;
  kind?: string;
  retained?: boolean;
};
const CHUNK = 1_048_576;
const pause = () => new Promise((resolve) => setTimeout(resolve, 500));
async function releaseCompleted(id: string, progress: (text: string) => void) {
  try {
    await api(transferPath(id), { method: "DELETE" });
  } catch {
    progress(
      `The model is ready. Temporary snapshot files can be released in Operations · ${id}`,
    );
  }
}
export function transferPath(id: string) {
  if (!/^transfer-[a-f0-9-]{36}$/.test(id))
    throw Error("Invalid snapshot transfer identity.");
  return `/snapshot-transfers/${id}`;
}
export async function waitTransfer(
  item: Transfer,
  progress: (text: string) => void,
) {
  const until = Date.now() + 30 * 60_000;
  while (["queued", "running"].includes(item.status) && Date.now() < until) {
    progress(`Checking snapshot locally · ${item.id}`);
    await pause();
    item = await api<Transfer>(transferPath(item.id));
  }
  if (item.status !== "completed")
    throw Error(
      `Snapshot ${item.id}: ${item.error || item.status}. No automatic retry was started.`,
    );
  progress("");
  return item;
}
export async function exportTransfer(
  adm: Adm,
  progress: (text: string) => void,
) {
  const item = await api<Transfer>("/snapshot-transfers", {
    method: "POST",
    body: {
      kind: "export",
      adm_id: adm.id,
      revision_id: adm.revision_id,
      idempotency_key: crypto.randomUUID(),
    },
  });
  return waitTransfer(item, progress);
}
async function uploadChunk(
  item: Transfer,
  offset: number,
  chunk: Blob | ArrayBuffer,
) {
  const response = await fetch(
    `/api/v1${transferPath(item.id)}/bytes?offset=${offset}`,
    {
      method: "PUT",
      headers: {
        "Content-Type": "application/octet-stream",
        "X-ADM-Client": "console",
      },
      body: chunk,
      credentials: "omit",
      signal: AbortSignal.timeout(30_000),
    },
  );
  const result = await response.json();
  if (!response.ok)
    throw Error(
      `${result.message || "Snapshot upload stopped"} · transfer ${item.id}. Its committed chunks are retained.`,
    );
  return result as Transfer;
}
export async function importTransfer(
  file: File,
  name: string,
  mode: string,
  progress: (text: string) => void,
) {
  // The service hashes exact journaled chunks and checks the archive's own
  // checksum. No whole-file browser allocation is needed, even at 2 GiB.
  let item = await api<Transfer>("/snapshot-transfers", {
    method: "POST",
    body: {
      kind: "import",
      name,
      mode,
      bytes: file.size,
      idempotency_key: crypto.randomUUID(),
    },
  });
  for (let offset = 0; offset < file.size; offset += CHUNK) {
    progress(
      `Uploading snapshot · ${Math.floor((100 * offset) / file.size)}% · ${item.id}`,
    );
    item = await uploadChunk(item, offset, file.slice(offset, offset + CHUNK));
  }
  item = await api<Transfer>(`${transferPath(item.id)}/complete`, {
    method: "POST",
  });
  const result = await waitTransfer(item, progress);
  if (!result.result)
    throw Error(`Snapshot ${item.id} has no confirmed model result.`);
  await releaseCompleted(item.id, progress);
  return result.result;
}
export function downloadTransfer(item: Transfer) {
  const link = document.createElement("a");
  link.href = `/api/v1${transferPath(item.id)}/download`;
  link.download = "model.snapshot.adm";
  link.click();
}
export async function cloneTransfer(
  adm: Adm,
  name: string,
  progress: (text: string) => void,
) {
  const source = await exportTransfer(adm, progress);
  let target = await api<Transfer>("/snapshot-transfers", {
    method: "POST",
    body: {
      kind: "import",
      name,
      mode: adm.mode,
      bytes: source.bytes,
      digest: source.digest,
      idempotency_key: crypto.randomUUID(),
    },
  });
  for (let offset = 0; offset < source.bytes!; offset += CHUNK) {
    progress(
      `Copying accepted knowledge · ${Math.floor((100 * offset) / source.bytes!)}%`,
    );
    const response = await fetch(
      `/api/v1${transferPath(source.id)}/bytes?offset=${offset}`,
      { credentials: "omit", signal: AbortSignal.timeout(30_000) },
    );
    if (!response.ok)
      throw Error(
        `Snapshot ${source.id} could not be read. The copy remains unaccepted.`,
      );
    target = await uploadChunk(target, offset, await response.arrayBuffer());
  }
  target = await api<Transfer>(`${transferPath(target.id)}/complete`, {
    method: "POST",
  });
  const result = await waitTransfer(target, progress);
  if (!result.result)
    throw Error(`Snapshot ${target.id} has no confirmed model result.`);
  await releaseCompleted(source.id, progress);
  await releaseCompleted(target.id, progress);
  return result.result;
}
