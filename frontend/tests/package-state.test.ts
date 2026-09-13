import assert from "node:assert/strict";
import test from "node:test";

import {
  reorderPackageMembers,
  splitPackageAliases,
} from "../src/app/packages/package-state.ts";

test("normalizes Persian and Latin alias separators", () => {
  assert.deepEqual(splitPackageAliases(" مشهد، اخبار فوری, ویژه "), [
    "مشهد",
    "اخبار فوری",
    "ویژه",
  ]);
});

test("reorders members without mutating the original selection", () => {
  const current = ["first", "second", "third"];
  assert.deepEqual(reorderPackageMembers(current, 1, -1), ["second", "first", "third"]);
  assert.deepEqual(current, ["first", "second", "third"]);
  assert.equal(reorderPackageMembers(current, 0, -1), current);
});
