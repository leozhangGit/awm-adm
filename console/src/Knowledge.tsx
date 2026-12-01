import { useEffect, useRef, useState } from "react";
import { Badge, Notice } from "./components.tsx";
import type { Adm } from "./types.ts";
import { ModelCapacity } from "./ModelCapacity.tsx";
import { knowledgePages, type KnowledgeState } from "./knowledge-pages.ts";

export function Knowledge({ adm }: { adm: Adm }) {
  const [query, setQuery] = useState("");
  const [kind, setKind] = useState("");
  return (
    <section className="panel">
      <div className="section-title">
        <div>
          <p className="eyebrow">ACCEPTED KNOWLEDGE</p>
          <h2>Model & evidence</h2>
        </div>
      </div>
      <div className="two-columns">
        <label>
          Search knowledge
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="A name, rule, unit or source…"
            maxLength={256}
          />
        </label>
        <label>
          Show
          <select value={kind} onChange={(e) => setKind(e.target.value)}>
            <option value="">All knowledge</option>
            <option value="declaration">Declarations</option>
            <option value="evidence">Evidence</option>
          </select>
        </label>
      </div>
      <KnowledgeResults
        key={JSON.stringify([adm.id, adm.revision_id, query, kind])}
        adm={adm.id}
        query={query}
        kind={kind}
      />
      <p className="footnote">
        These are the model’s current accepted declarations and supporting
        evidence. A recorded source does not establish external truth.
      </p>
      <ModelCapacity id={adm.id} revision={adm.revision_id || ""} />
    </section>
  );
}

function KnowledgeResults({
  adm,
  query,
  kind,
}: {
  adm: string;
  query: string;
  kind: string;
}) {
  const [{ page, error, busy }, setState] = useState<KnowledgeState>({
    page: null,
    error: "",
    busy: true,
  });
  const reader = useRef<ReturnType<typeof knowledgePages> | null>(null);
  useEffect(() => {
    const current = knowledgePages(adm, query, kind, setState);
    reader.current = current;
    const timer = setTimeout(() => void current.load(), 180);
    return () => {
      clearTimeout(timer);
      current.dispose();
    };
  }, [adm, query, kind]);
  return (
    <>
      {page && <Badge>{page.total} matches</Badge>}
      {error && <Notice error>{error}</Notice>}
      {busy && <p role="status">Searching…</p>}
      {page?.items.map((item) => (
        <article className="knowledge-entry" key={item.id}>
          <div className="section-title">
            <h3>{item.label || item.name}</h3>
            <Badge>{item.kind}</Badge>
          </div>
          <p className="chat-prose">{item.description}</p>
          {item.capability && (
            <details>
              <summary>Capability meaning and scope</summary>
              {item.capability.status === "available" ? (
                item.capability.descriptions.map((d) => (
                  <div key={d.artifact_id}>
                    <p className="chat-prose">{d.purpose}</p>
                    {d.description_abbreviated && (
                      <p className="footnote">
                        Some meanings are abbreviated; the linked evidence
                        retains the complete conditions.
                      </p>
                    )}
                    <p className="footnote">{d.scope}</p>
                    <p className="footnote">
                      Proposed meaning; retained examples do not establish
                      real-world truth.
                    </p>
                  </div>
                ))
              ) : (
                <p>
                  Multiple descriptions need review. The accepted definition
                  remains available.
                </p>
              )}
            </details>
          )}
          {Boolean(item.evidence?.length) && (
            <ul className="knowledge-support">
              {item.evidence?.map((e) => (
                <li key={e.id}>
                  <strong>{e.source}</strong> — {e.description}
                </li>
              ))}
            </ul>
          )}
          {item.excerpt && (
            <blockquote className="chat-prose">{item.excerpt}</blockquote>
          )}
        </article>
      ))}
      {!busy && page && !page.items.length && (
        <p className="empty">
          {query || kind
            ? "No accepted knowledge matches this search."
            : "This model is empty. Teach it a rule or supply material to begin."}
        </p>
      )}
      {page?.next_cursor != null && (
        <button disabled={busy} onClick={() => void reader.current?.load()}>
          Load more
        </button>
      )}
      {!page && error && (
        <button disabled={busy} onClick={() => void reader.current?.load()}>
          Try again
        </button>
      )}
    </>
  );
}
