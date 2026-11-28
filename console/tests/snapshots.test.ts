import assert from "node:assert/strict";
import { test } from "node:test";
import { importTransfer, transferPath } from "../src/snapshots.ts";

const id = "transfer-11111111-1111-4111-8111-111111111111";
test("streamed import sends bounded chunks once and preserves success if cleanup fails", async (t) => {
  const offsets: number[] = [],
    sizes: number[] = [],
    notes: string[] = [];
  const model = { id: "new-model" };
  const file = new File([new Uint8Array(2_097_153)], "sample.adm");
  t.mock.method(file, "arrayBuffer", () => {
    throw Error("whole-file read");
  });
  t.mock.method(file, "text", () => {
    throw Error("whole-file read");
  });
  let creates = 0,
    completes = 0;
  t.mock.method(
    globalThis,
    "fetch",
    async (path: string, options: RequestInit) => {
      if (options.method === "POST" && path.endsWith("/snapshot-transfers")) {
        creates++;
        const body = JSON.parse(options.body as string);
        assert.equal(body.bytes, file.size);
        assert.equal(body.digest, undefined);
        return Response.json({ id, status: "uploading", received_bytes: 0 });
      }
      if (options.method === "PUT") {
        offsets.push(
          Number(new URL(path, "http://localhost").searchParams.get("offset")),
        );
        sizes.push((options.body as Blob).size);
        return Response.json({ id, status: "uploading" });
      }
      if (path.endsWith("/complete")) {
        completes++;
        return Response.json({ id, status: "completed", result: model });
      }
      assert.equal(options.method, "DELETE");
      return Response.json({ code: "busy", message: "busy" }, { status: 409 });
    },
  );
  assert.equal(
    (await importTransfer(file, "Copy", "backward", (n) => notes.push(n))).id,
    model.id,
  );
  assert.deepEqual(offsets, [0, 1_048_576, 2_097_152]);
  assert.deepEqual(sizes, [1_048_576, 1_048_576, 1]);
  assert.equal(creates, 1);
  assert.equal(completes, 1);
  assert.ok(notes.some((n) => n.includes("model is ready")));
});

test("uncertain upload stops without duplicate mutation or activation", async (t) => {
  let calls = 0;
  t.mock.method(
    globalThis,
    "fetch",
    async (_path: string, options: RequestInit) => {
      calls++;
      if (options.method === "POST")
        return Response.json({ id, status: "uploading" });
      throw Error("Connection lost");
    },
  );
  await assert.rejects(
    importTransfer(
      new File(["bytes"], "sample.adm"),
      "Copy",
      "backward",
      () => {},
    ),
    /Connection lost/,
  );
  assert.equal(calls, 2);
  assert.throws(() => transferPath("../../private"), /identity/);
});
