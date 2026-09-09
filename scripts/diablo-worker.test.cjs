const { test } = require("node:test");
const assert = require("node:assert/strict");
const vm = require("node:vm");
const fs = require("node:fs");

test("worker acknowledges actual timer freeze, rebases time, and isolates input", () => {
  let now = 100,
    tick,
    listener;
  const messages = [];
  const w = {
    performance: { now: () => now },
    setInterval: (callback) => {
      tick = callback;
      return 1;
    },
    postMessage: (m) => messages.push(m),
    addEventListener: (_, callback) => {
      listener = callback;
    },
    XMLHttpRequest: class {
      open() {}
    },
    importScripts() {
      w.DApi = {};
    },
  };
  w.self = w;
  vm.runInNewContext(fs.readFileSync("web/diablo-worker.js", "utf8"), w);
  let simulations = 0;
  w.setInterval(() => {
    simulations++;
    w.postMessage({ action: "render" });
  }, 50);
  const dispatch = (data) => {
    let blocked = false;
    listener({
      data,
      stopImmediatePropagation() {
        blocked = true;
      },
    });
    return blocked;
  };
  now = 150;
  tick();
  assert.equal(simulations, 1);
  assert.equal(dispatch({ action: "event" }), false);
  now = 175;
  dispatch({ action: "clip-pause", paused: true, request: 11 });
  assert.equal(messages.at(-1).request, 11);
  assert.equal(messages.at(-1).paused, true);
  assert.equal(messages.at(-1).frames, 1);
  now = 10175;
  tick();
  tick();
  assert.equal(simulations, 1);
  assert.equal(w.performance.now(), 175);
  for (const action of ["event", "packet", "packetBatch"])
    assert.equal(dispatch({ action }), true);
  // Duplicate pause is idempotent; it must not lose the original freeze time.
  dispatch({ action: "clip-pause", paused: true, request: 12 });
  assert.equal(messages.at(-1).virtualTime, 175);
  dispatch({ action: "clip-pause", paused: false, request: 13 });
  assert.equal(messages.at(-1).paused, false);
  now += 50;
  tick();
  assert.equal(simulations, 2);
  assert.equal(messages.at(-1).clipTime, 225);
  assert.equal(dispatch({ action: "event" }), false);
  assert.doesNotThrow(() => w.DApi.use_websocket(false));
  assert.throws(() => w.DApi.use_websocket(true), /Single Player/);
});
