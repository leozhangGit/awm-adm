import { api } from "./api.ts";

export type KnowledgeEntry = {
  id: string;
  name: string;
  label?: string;
  kind: string;
  category: string;
  description: string;
  excerpt?: string;
  capability?: {
    status: string;
    descriptions: {
      artifact_id: string;
      purpose: string;
      description_abbreviated?: boolean;
      scope: string;
      authority: string;
    }[];
  };
  evidence?: {
    id: string;
    source: string;
    kind: string;
    description: string;
  }[];
};
export type KnowledgePage = {
  items: KnowledgeEntry[];
  next_cursor: number | null;
  total: number;
  revision_id: string;
};
export type KnowledgeState = {
  page: KnowledgePage | null;
  busy: boolean;
  error: string;
};

// One reader owns one model/search/revision window. Disposing it fences late
// replies, including a transport that finishes after cancellation.
export function knowledgePages(
  adm: string,
  query: string,
  kind: string,
  changed: (state: KnowledgeState) => void,
) {
  const abort = new AbortController();
  let page: KnowledgePage | null = null;
  let busy = false;
  return {
    dispose: () => abort.abort(),
    async load() {
      if (abort.signal.aborted || busy || page?.next_cursor === null) return;
      busy = true;
      changed({ page, busy, error: "" });
      const params = new URLSearchParams({ query, limit: "30" });
      if (kind) params.set("kind", kind);
      if (page) {
        params.set("after", String(page.next_cursor));
        params.set("revision", page.revision_id);
      }
      try {
        const next = await api<KnowledgePage>(
          `/adms/${adm}/knowledge?${params}`,
          { signal: abort.signal },
        );
        if (abort.signal.aborted) return;
        if (page && next.revision_id !== page.revision_id)
          throw Error(
            "The model changed. Search again to load current knowledge.",
          );
        page = { ...next, items: [...(page?.items || []), ...next.items] };
        changed({ page, busy: false, error: "" });
      } catch (e) {
        if (!abort.signal.aborted)
          changed({ page, busy: false, error: (e as Error).message });
      } finally {
        busy = false;
      }
    },
  };
}
