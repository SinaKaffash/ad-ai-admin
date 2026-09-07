import assert from "node:assert/strict";
import test from "node:test";

import { apiErrorMessage } from "../src/app/auth.ts";

test("uses the backend safe error message", async () => {
  const response = new Response(
    JSON.stringify({ error: { code: "INVALID_CREDENTIALS", message: "Invalid credentials." } }),
    { status: 401, headers: { "Content-Type": "application/json" } },
  );
  assert.equal(await apiErrorMessage(response, "fallback"), "Invalid credentials.");
});

test("uses validation and fallback messages safely", async () => {
  const validation = new Response(JSON.stringify({ detail: [{ msg: "Enter a valid email." }] }), {
    status: 422,
    headers: { "Content-Type": "application/json" },
  });
  assert.equal(await apiErrorMessage(validation, "fallback"), "Enter a valid email.");
  assert.equal(await apiErrorMessage(new Response("proxy failure", { status: 502 }), "Unavailable"), "Unavailable");
});
