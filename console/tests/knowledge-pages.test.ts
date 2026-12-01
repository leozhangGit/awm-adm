import assert from "node:assert/strict";
import test from "node:test";
import { knowledgePages, type KnowledgeState } from "../src/knowledge-pages.ts";

const item = (id: string) => ({
  id,
  name: id,
  kind: "function",
  category: "declaration",
  description: id,
});
const page = (ids: string[], next: number | null, revision = "r1") => ({
  items: ids.map(item),
  next_cursor: next,
  total: 31,
  revision_id: revision,
});

test("knowledge uses bounded pages even when the whole-model route is unavailable", async (t) => {
  const calls: URL[] = [],
    states: KnowledgeState[] = [];
  t.mock.method(
    globalThis,
    "fetch",
    async (path: string, options: RequestInit) => {
      const url = new URL(path, "http://localhost");
      calls.push(url);
      assert.equal(options.method, "GET");
      if (url.pathname.endsWith("/model"))
        return Response.json(
          { code: "representation_required" },
          { status: 413 },
        );
      assert.equal(url.pathname, "/api/v1/adms/large-model/knowledge");
      assert.equal(url.searchParams.get("limit"), "30");
      assert.equal(url.searchParams.get("query"), "rule & evidence");
      if (!url.searchParams.has("after"))
        return Response.json(
          page(
            Array.from({ length: 30 }, (_, i) => String(i)),
            30,
          ),
        );
      assert.equal(url.searchParams.get("after"), "30");
      assert.equal(url.searchParams.get("revision"), "r1");
      return Response.json(page(["30"], null));
    },
  );
  const reader = knowledgePages(
    "large-model",
    "rule & evidence",
    "declaration",
    (s) => states.push(s),
  );
  await reader.load();
  assert.equal(calls.length, 1); // No automatic traversal of all knowledge.
  assert.equal(states.at(-1)?.page?.items.length, 30);
  await reader.load();
  assert.equal(states.at(-1)?.page?.items.length, 31);
  await reader.load();
  assert.equal(calls.length, 2);
  reader.dispose();
});

test("failed and stale pages retain their cursor and cannot mix revisions", async (t) => {
  const states: KnowledgeState[] = [];
  let call = 0;
  t.mock.method(globalThis, "fetch", async (path: string) => {
    assert.equal(
      new URL(path, "http://localhost").searchParams.has("kind"),
      false,
    );
    if (++call === 1) return Response.json(page(["first"], 1));
    assert.equal(
      new URL(path, "http://localhost").searchParams.get("after"),
      "1",
    );
    if (call === 2) throw Error("Offline");
    if (call === 3) return Response.json(page(["other revision"], null, "r2"));
    return Response.json(page(["second"], null));
  });
  const reader = knowledgePages("model", "", "", (s) => states.push(s));
  await reader.load();
  await reader.load();
  assert.equal(states.at(-1)?.error, "Offline");
  assert.deepEqual(
    states.at(-1)?.page?.items.map((x) => x.id),
    ["first"],
  );
  await reader.load();
  assert.match(states.at(-1)!.error, /model changed/);
  assert.deepEqual(
    states.at(-1)?.page?.items.map((x) => x.id),
    ["first"],
  );
  await reader.load();
  assert.deepEqual(
    states.at(-1)?.page?.items.map((x) => x.id),
    ["first", "second"],
  );
  assert.equal(states.at(-1)?.error, "");
  reader.dispose();
});

test("disposing a search fences late replies and duplicate clicks make one request", async (t) => {
  let finish!: (r: Response) => void;
  const states: KnowledgeState[] = [];
  let calls = 0;
  t.mock.method(globalThis, "fetch", async () => {
    calls++;
    return new Promise<Response>((resolve) => {
      finish = resolve;
    });
  });
  const reader = knowledgePages("old-model", "old search", "", (s) =>
    states.push(s),
  );
  const pending = reader.load();
  await reader.load();
  assert.equal(calls, 1);
  reader.dispose();
  const count = states.length;
  finish(Response.json(page(["late"], null)));
  await pending;
  await reader.load();
  assert.equal(states.length, count);
  assert.equal(calls, 1);
});
