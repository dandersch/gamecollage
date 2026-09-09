const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
require("../web/challenge-rules.js");
const R = globalThis.ChallengeRules;
const initial = {
  valid: true,
  level: 1,
  time: 100,
  health: 100,
  armor: 20,
  kills: 7,
  loot: 8,
  secrets: 2,
  totalSecrets: 6,
  totalKills: 23,
  ammo: [25, 3, 0, 0],
  x: 0,
  y: 0,
  ground: true,
  speed: 100,
  vz: 0,
  water: false,
  events: [],
};
const task = (game, id) =>
  R.create(
    R.decks[game].find((s) => s.id === id),
    { ...initial },
  );
const step = (game, t, values) =>
  R.update(game, t, { ...t.previous, ...values });

test("clean kills use deltas, damage resets, death/respawn never awards progress", () => {
  for (const game of ["doom", "quake"]) {
    const t = task(game, "clean");
    assert.equal(step(game, t, {}), false);
    step(game, t, { kills: 8 });
    assert.equal(t.progress, 1);
    step(game, t, { kills: 9, armor: 19 });
    assert.equal(t.progress, 0);
    step(game, t, { kills: 10, health: 0 });
    step(game, t, { kills: 0, health: 100 });
    assert.equal(t.progress, 0);
    assert.equal(step(game, t, { kills: 2 }), true);
  }
});
test("courier measures actual distance, rejects teleports and resets on ammo use", () => {
  const t = task("doom", "courier");
  step("doom", t, { x: 30, y: 40 });
  assert.equal(t.progress, 50);
  step("doom", t, { x: 1000, y: 40 });
  assert.equal(t.progress, 50);
  step("doom", t, { ammo: [24, 3, 0, 0] });
  assert.equal(t.progress, 0);
  for (let i = 1; i <= 6; i++)
    assert.equal(step("doom", t, { x: 1000 + i * 200 }), i === 6);
});
test("treasure, secret and combo require new events and both combo ingredients", () => {
  const loot = task("doom", "loot");
  assert.equal(step("doom", loot, { loot: 11 }), false);
  assert.equal(step("doom", loot, { loot: 12 }), true);
  for (const game of ["doom", "quake"]) {
    const secret = task(game, "secret");
    assert.equal(step(game, secret, { secrets: 2 }), false);
    assert.equal(step(game, secret, { secrets: 3 }), true);
  }
  const combo = task("doom", "combo");
  assert.equal(step("doom", combo, { kills: 20 }), false);
  assert.equal(combo.progress, 1);
  assert.equal(step("doom", combo, { loot: 10 }), true);
});
test("new levels and invalid/menu samples do not manufacture pickups", () => {
  const t = task("quake", "armor");
  step("quake", t, { armor: 40 });
  step("quake", t, { time: 0, armor: 100 });
  assert.equal(t.progress, 0);
  step("quake", t, { valid: false, armor: 200 });
  step("quake", t, { valid: true, armor: 200 });
  assert.equal(t.progress, 0);
  assert.equal(step("quake", t, { armor: 225 }), true);
});
test("moving jumps exclude ledge falls, stationary jumps, water and repeated airborne samples", () => {
  const t = task("quake", "hops");
  for (const bad of [
    { vz: -100, speed: 100 },
    { vz: 200, speed: 0 },
    { vz: 200, speed: 100, water: true },
  ]) {
    step("quake", t, { ground: true, water: false });
    step("quake", t, { ground: false, ...bad });
  }
  assert.equal(t.progress, 0);
  for (let i = 1; i <= 4; i++) {
    step("quake", t, { ground: true, water: false });
    assert.equal(
      step("quake", t, { ground: false, speed: 100, vz: 200 }),
      i === 4,
    );
    step("quake", t, { ground: false });
    assert.equal(t.progress, i);
  }
});
test("supplies count gains per ammo type, not net ammo or weapon switches", () => {
  const t = task("quake", "supplies");
  step("quake", t, { ammo: [20, 18, 0, 0] });
  assert.equal(t.progress, 15);
  assert.equal(step("quake", t, { ammo: [25, 18, 0, 0] }), true);
});
test("Neverball streak, bank and goal have distinct success/failure semantics", () => {
  const streak = task("neverball", "streak"),
    bank = task("neverball", "bank");
  for (const t of [streak, bank])
    step("neverball", t, { events: ["coin", "coin", "fail", "coin"] });
  assert.equal(streak.progress, 1);
  assert.equal(bank.progress, 3);
  assert.equal(
    step("neverball", streak, { events: ["coin", "coin", "coin", "fail"] }),
    true,
  );
  assert.equal(
    step("neverball", bank, { events: ["coin", "coin", "coin"] }),
    true,
  );
  const goal = task("neverball", "goal");
  assert.equal(
    step("neverball", goal, { events: ["coin", "bump", "fail"] }),
    false,
  );
  assert.equal(step("neverball", goal, { events: ["goal"] }), true);
});
test("rebound preserves event order within a single sample and resets after failure", () => {
  const t = task("neverball", "rebound");
  step("neverball", t, { events: ["coin", "coin", "bump"] });
  assert.equal(t.progress, 1);
  step("neverball", t, { events: ["coin", "fail", "coin"] });
  assert.equal(t.progress, 0);
  assert.equal(
    step("neverball", t, { events: ["bump", "coin", "coin"] }),
    true,
  );
});
test("random choices cover every card, avoid last card and exhausted Quake objectives", () => {
  for (const game of Object.keys(R.decks)) {
    const seen = new Set(
      Array.from(
        { length: 100 },
        (_, i) => R.pick(game, initial, null, () => i / 100).id,
      ),
    );
    assert.equal(seen.size, R.decks[game].length);
    for (const spec of R.decks[game])
      assert.notEqual(R.pick(game, initial, spec.id, () => 0).id, spec.id);
  }
  for (let i = 0; i < 100; i++)
    assert.ok(
      !["secret", "clean"].includes(
        R.pick(
          "quake",
          { ...initial, secrets: 6, kills: 22 },
          null,
          () => i / 100,
        ).id,
      ),
    );
});

function host() {
  const elements = new Map();
  const get = (id) => {
    if (!elements.has(id)) elements.set(id, { checked: true });
    return elements.get(id);
  };
  let current = "doom",
    interval,
    busy = false,
    disposed = 0,
    starts = 0;
  const samples = Object.fromEntries(
    ["doom", "quake", "neverball"].map((id) => [id, { ...initial }]),
  );
  const context = vm.createContext({
    document: { getElementById: get },
    structuredClone,
    console: { info() {}, warn() {} },
    Math: Object.assign(Object.create(Math), { random: () => 0 }),
    setInterval: (f) => {
      interval = f;
      return 1;
    },
    clearInterval: () => {
      interval = null;
    },
    ChallengeRules: {
      ...R,
      pick: (game, sample, last) => R.pick(game, sample, last, () => 0),
    },
    createChallengeTelemetry: async () => ({
      start() {
        starts++;
      },
      dispose() {
        disposed++;
      },
      sample: (id) => ({ ...samples[id] }),
    }),
    Collage: {
      snapshot: () => ({ current, busy, started: true }),
      activate: async (id) => {
        current = id;
      },
    },
  });
  context.window = context;
  vm.runInContext(fs.readFileSync("web/challenge-mode.js", "utf8"), context);
  return {
    context,
    get,
    samples,
    tick: () => interval?.(),
    switch: (id) => {
      current = id;
    },
    busy: (value) => {
      busy = value;
    },
    stats: () => ({ current, disposed, starts }),
  };
}
test("relay completes once, switches to a different game, preserves manual-switch progress", async () => {
  const h = host();
  await h.context.ChallengeMode.start();
  const t = h.context.ChallengeMode.snapshot().tasks.doom;
  assert.equal(t.id, "clean");
  h.samples.doom.kills += 1;
  h.tick();
  const before = h.context.ChallengeMode.snapshot().tasks.doom.progress;
  h.switch("quake");
  h.tick();
  h.switch("doom");
  h.tick();
  assert.equal(h.context.ChallengeMode.snapshot().tasks.doom.progress, before);
  h.samples.doom.kills += 2;
  h.samples.doom.loot += 5;
  h.busy(true);
  h.tick();
  assert.equal(h.context.ChallengeMode.snapshot().completed, 0);
  h.busy(false);
  h.tick();
  h.tick();
  h.tick();
  assert.equal(h.context.ChallengeMode.snapshot().completed, 1);
  assert.notEqual(h.stats().current, "doom");
  assert.ok(h.context.ChallengeMode.snapshot().tasks[h.stats().current]);
  h.get("challenge-mode").checked = false;
  await h.get("challenge-mode").onchange();
  h.tick();
  assert.equal(h.stats().disposed, 1);
  assert.equal(h.get("challenge-hud").hidden, true);
});
test("relay never selects disabled Neverball even at the upper random boundary", async () => {
  const h = host();
  h.context.Math.random = () => 0.999999;
  await h.context.ChallengeMode.start();
  h.samples.doom.kills += 2;
  h.tick();
  assert.equal(h.stats().current, "quake");
  h.tick();
  for (let i = 0; i < 4; i++) {
    Object.assign(h.samples.quake, { ground: false, vz: 200 });
    h.tick();
    Object.assign(h.samples.quake, { ground: true, vz: 0 });
    h.tick();
  }
  assert.equal(h.context.ChallengeMode.snapshot().completed, 2);
  assert.equal(h.stats().current, "doom");
});
test("Diablo detours do not draw challenges or discard another game's progress", async () => {
  const h = host();
  await h.context.ChallengeMode.start();
  h.samples.doom.kills++;
  h.tick();
  h.switch("diablo");
  h.tick();
  h.get("challenge-redraw").onclick();
  assert.equal(h.context.ChallengeMode.snapshot().enabled, true);
  assert.equal(h.context.ChallengeMode.snapshot().tasks.diablo, undefined);
  assert.equal(h.get("challenge-hud").hidden, true);
  h.switch("doom");
  h.tick();
  assert.equal(h.context.ChallengeMode.snapshot().tasks.doom.progress, 1);
  assert.equal(h.get("challenge-hud").hidden, false);
});
test("disabling during verification cannot enable stale observers; failure leaves free play", async () => {
  const h = host();
  let resolve;
  h.context.createChallengeTelemetry = () =>
    new Promise((r) => {
      resolve = r;
    });
  const pending = h.context.ChallengeMode.start();
  h.get("challenge-mode").checked = false;
  await h.get("challenge-mode").onchange();
  resolve({
    start() {
      throw Error("stale observer installed");
    },
  });
  await pending;
  assert.equal(h.context.ChallengeMode.snapshot().enabled, false);
  h.get("challenge-mode").checked = true;
  h.context.createChallengeTelemetry = async () => {
    throw Error("Unsupported build");
  };
  await h.get("challenge-mode").onchange();
  assert.equal(h.get("challenge-mode").checked, false);
  assert.match(h.get("challenge-status").textContent, /Unsupported build/);
});
