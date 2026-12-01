import test from "node:test";
import assert from "node:assert/strict";
import { attachmentPages } from "../src/attachment-pages.ts";

test("ordinary polls preserve progress through older file pages", () => {
  const p = attachmentPages();
  assert.equal(p.refresh([305, 206], 206), 206);
  assert.equal(p.loaded(106), 106);
  assert.equal(p.refresh([306, 207], 207), 106);
  assert.equal(p.loaded(6), 6);
  assert.equal(p.refresh([306, 207], 207), 6);
  assert.equal(p.loaded(null), null);
  assert.equal(p.refresh([306, 207], 207), null);
});
test("bulk uploads keep a reachable cursor to missing files even after older pages were exhausted", () => {
  const p = attachmentPages();
  assert.equal(p.refresh([], null), null);
  assert.equal(p.refresh([105, 6], 6), 6);
  p.loaded(null);
  assert.equal(p.refresh([400, 301], 301), 301);
  assert.equal(p.loaded(201), 201);
  assert.equal(p.refresh([400, 301], 301), 201);
});
