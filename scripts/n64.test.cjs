const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

function runtime() {
  let now = 100,
    active = false,
    adapter;
  const inputs = [],
    failures = [],
    listeners = {};
  const emulator = {
    started: true,
    paused: false,
    canvas: {},
    Module: { HEAPU8: new Uint8Array(16) },
    pause() {
      this.paused = true;
    },
    play() {
      this.paused = false;
    },
    startGame() {
      const config = this.gameManager.FS.config;
      assert.deepEqual(config.match(/^audio_latency.*$/gm), [
        "audio_latency = 128",
      ]);
      assert.ok(config.includes("video_vsync = true"));
      this.coreInitialized = true;
    },
    startButtonClicked(button) {
      button.remove();
      this.startRequested = true;
      // The pinned core.json has no retroarchOpts. Downloading it overwrites
      // any descriptor set in ready, before GameManager writes retroarch.cfg.
      this.retroarchOpts = undefined;
      this.startGame();
    },
    startGameError() {},
    gameManager: {
      FS: {
        config:
          'audio_latency = "128"\nvideo_vsync = true\naudio_latency = "64"\n',
        readFile() {
          return this.config;
        },
        writeFile(path, value) {
          assert.equal(path, "/home/web_user/.config/retroarch/retroarch.cfg");
          this.config = value;
        },
      },
      simulateInput: (...args) => inputs.push(args),
      functions: { getFrameNum: () => 17 },
    },
  };
  const context = {
    URLSearchParams,
    location: {
      search:
        "?id=n64-test&rom=/games/n64/test.z64&state=/presets/n64/test.state",
    },
    performance: { now: () => now },
    Date: { now: () => 1000 },
    document: {
      getElementById: () => ({}),
      querySelector: () => ({ remove() {} }),
      createElement: () => ({}),
      head: { appendChild() {} },
    },
    addEventListener: (type, cb) => {
      listeners[type] = cb;
    },
    EJS_emulator: emulator,
    Clip: {
      snapshot: () => ({ active }),
      fail: (error) => failures.push(error),
      install: async (value) => {
        adapter = value;
        value.pause();
      },
    },
  };
  context.window = context;
  vm.runInNewContext(fs.readFileSync("web/n64-adapter.js", "utf8"), context);
  context.EJS_onGameStart();
  return {
    context,
    emulator,
    inputs,
    failures,
    listeners,
    adapter,
    now: (value) => {
      now = value;
    },
    active: (value) => {
      active = value;
    },
  };
}

test("N64 pause is idempotent, prevents delayed play and rebases inactive time", () => {
  const r = runtime();
  assert.equal(r.emulator.paused, true);
  r.emulator.play();
  assert.equal(r.emulator.paused, true);
  r.now(6100);
  r.adapter.pause();
  assert.equal(r.adapter.snapshot().virtualTime, 100);
  r.active(true);
  r.adapter.resume();
  assert.equal(r.emulator.paused, false);
  r.now(6137);
  assert.equal(r.adapter.snapshot().virtualTime, 137);
  // A native emulator-menu pause must survive a collage detour.
  r.emulator.pause();
  r.adapter.pause();
  r.now(9999);
  r.adapter.resume();
  assert.equal(r.emulator.paused, true);
});

test("N64 stick and buttons have distinct ranges, and pause clears every input", () => {
  const r = runtime();
  r.active(true);
  r.adapter.resume();
  const event = (code) => ({
    code,
    preventDefault() {},
    stopImmediatePropagation() {},
  });
  r.listeners.keydown(event("KeyW"));
  assert.deepEqual(r.inputs.at(-1), [0, 19, 32767]);
  r.listeners.keydown(event("KeyX"));
  assert.deepEqual(r.inputs.at(-1), [0, 0, 1]);
  r.listeners.keyup(event("KeyW"));
  assert.deepEqual(r.inputs.at(-1), [0, 19, 0]);
  r.adapter.pause();
  assert.equal(r.adapter.snapshot().heldButtons.length, 0);
  assert.deepEqual(
    r.inputs.slice(-24),
    Array.from({ length: 24 }, (_, i) => [0, i, 0]),
  );
});

test("N64 uses supplied ROM/state without threading and forwards startup errors", () => {
  const r = runtime();
  assert.equal(r.context.EJS_gameUrl, "/games/n64/test.z64");
  assert.equal(r.context.EJS_gameName, "n64-test");
  assert.equal(r.context.EJS_loadStateURL, "/presets/n64/test.state");
  assert.equal(r.context.EJS_threads, false);
  assert.equal(r.context.EJS_startOnLoaded, false);
  assert.equal(r.emulator.startRequested, undefined);
  r.context.EJS_ready();
  assert.equal(r.emulator.startRequested, true);
  assert.equal(r.emulator.coreInitialized, true);
  r.emulator.startGameError("Missing ROM");
  assert.deepEqual(r.failures, ["Missing ROM"]);
});
