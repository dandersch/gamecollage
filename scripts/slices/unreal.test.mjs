import assert from "node:assert/strict";
import { test } from "node:test";
import { retained } from "./unreal.mjs";

const table = [
  { path: "Wall", className: "Texture", serialOffset: 56, serialSize: 3 },
  { path: "Water", className: "Sound", serialOffset: 21, serialSize: 4 },
  { path: "Script", className: "Function", serialOffset: 25, serialSize: 6 },
  { path: "Idle", className: "Mesh", serialOffset: 31, serialSize: 5 },
  { path: "Walk", className: "Mesh", serialOffset: 36, serialSize: 8 },
  { path: "Player", className: "Texture", serialOffset: 48, serialSize: 8 },
];

test("slice retains reads, map imports, code and table gaps at original offsets", () => {
  const ranges = retained(60, table, [5, 5], "World", new Set(["world.water"]));
  assert.deepEqual(ranges, [[0, 31], [44, 56], [59, 60]]);
});

test("a trace with no object coverage keeps the package intact", () => {
  assert.deepEqual(retained(60, table, [], "World", new Set()), [[0, 60]]);
  assert.throws(() => retained(60, table, [6], "World", new Set()), /Invalid export/);
});

test("an unobserved footstep variant stays available on another route", () => {
  assert.deepEqual(retained(60, table, [0], "DeusExSounds", new Set()), [[0, 60]]);
});
