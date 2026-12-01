import assert from "node:assert/strict";
import test from "node:test";
import { createServer } from "vite";

test("all model tabs render from metadata without a whole-model payload", async (t) => {
  const original = Object.getOwnPropertyDescriptor(
    globalThis,
    "sessionStorage",
  );
  Object.defineProperty(globalThis, "sessionStorage", {
    configurable: true,
    value: { getItem: () => null },
  });
  t.after(() => {
    if (original) Object.defineProperty(globalThis, "sessionStorage", original);
    else Reflect.deleteProperty(globalThis, "sessionStorage");
  });
  const server = await createServer({
    configFile: false,
    server: { middlewareMode: true, watch: null, ws: false },
  });
  try {
    const { render } = await server.ssrLoadModule(
      "/tests/model-view-render.tsx",
    );
    // Metadata deliberately contains no declaration or artifact bodies.
    const adm = {
      id: "large-model",
      name: "Large model",
      revision_id: "current-revision",
      status: "ready",
      mode: "backward",
      policy_epoch: 0,
      support_root: "sha256:test",
    };
    for (const [tab, expected] of [
      ["ask", "Your question"],
      ["teach", "What should the model learn?"],
      ["model", "Search knowledge"],
      ["history", "MODEL ACTIVITY"],
      ["settings", "Learning precedence"],
    ]) {
      const html = render(tab, adm);
      assert.ok(html.includes(expected), tab);
      assert.ok(!html.includes("Loading accepted model"), tab);
      assert.ok(!html.includes("streamed snapshot transfer"), tab);
    }
  } finally {
    await server.close();
  }
});
