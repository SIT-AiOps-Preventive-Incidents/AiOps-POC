import assert from "node:assert/strict";
import { test } from "node:test";
import { inRange, RANGES } from "./incidentRange.js";

// Saturday 29 Nov 2026, 14:00 in Bangkok
const now = Date.UTC(2026, 10, 29, 7, 0) / 1000;
const at = (d, h) => Date.UTC(2026, 10, d, h - 7, 0) / 1000;

test("today starts at midnight on the viewer's clock", () => {
  assert.ok(inRange({ detected_at: at(29, 0) + 60 }, "today", now, 7 * 3600));
  assert.ok(!inRange({ detected_at: at(28, 23) }, "today", now, 7 * 3600));
});

test("seven days and everything", () => {
  assert.ok(inRange({ detected_at: at(23, 12) }, "7d", now, 7 * 3600));
  assert.ok(!inRange({ detected_at: at(20, 12) }, "7d", now, 7 * 3600));
  assert.ok(inRange({ detected_at: at(1, 1) }, "all", now, 7 * 3600));
});

test("the choices start with today", () => {
  assert.deepEqual(RANGES.map((r) => r.value), ["today", "7d", "all"]);
});
