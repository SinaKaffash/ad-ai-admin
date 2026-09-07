import assert from "node:assert/strict";
import test from "node:test";

import { inboxViewState } from "../src/app/inbox-state.ts";

test("loading takes precedence", () => {
  assert.equal(inboxViewState({ loading: true, error: "ignored", count: 2 }), "loading");
});

test("error is shown after loading", () => {
  assert.equal(inboxViewState({ loading: false, error: "failed", count: 0 }), "error");
});

test("empty and ready states depend on real results", () => {
  assert.equal(inboxViewState({ loading: false, error: null, count: 0 }), "empty");
  assert.equal(inboxViewState({ loading: false, error: null, count: 1 }), "ready");
});
