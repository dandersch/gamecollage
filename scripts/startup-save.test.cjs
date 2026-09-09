const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

function loader(fetch) {
  const context = { fetch, Uint8Array, console: { info() {} } };
  context.window = context;
  vm.runInNewContext(fs.readFileSync("web/startup-save.js", "utf8"), context);
  return context.StartupSave;
}

test("optional saves: only 404 falls back, exact bytes survive, failures are explicit", async () => {
  let response = { status: 404 };
  const api = loader(async (url, options) => {
    assert.equal(url, "/presets/doom/doomsav0.dsg");
    assert.equal(options.cache, "no-store");
    return response;
  });
  assert.equal(await api.load("doom", "doomsav0.dsg"), null);
  response = { status: 503 };
  await assert.rejects(api.load("doom", "doomsav0.dsg"), /HTTP 503/);
  response = {
    ok: true,
    arrayBuffer: async () => new Uint8Array([3, 17, 255]).buffer,
  };
  assert.deepEqual([...(await api.load("doom", "doomsav0.dsg"))], [3, 17, 255]);
  response.arrayBuffer = async () => new ArrayBuffer(0);
  await assert.rejects(api.load("doom", "doomsav0.dsg"), /empty save/);
  await assert.rejects(
    loader(async () => {
      throw Error("offline");
    }).load("doom", "doomsav0.dsg"),
    /offline/,
  );
});

test("Quake preset is injected after persistent restore and before startup callback, once", () => {
  const order = [];
  let finish;
  const bytes = new Uint8Array([9, 2, 71]);
  const FS = {
    syncfs(populate, callback) {
      order.push(populate ? "populate" : "persist");
      finish = callback;
    },
    mkdirTree(path) {
      assert.equal(path, "/qwasm/id1");
    },
    writeFile(path, data) {
      assert.equal(path, "/qwasm/id1/collage.sav");
      assert.equal(data, bytes);
      order.push("preset");
    },
  };
  const original = FS.syncfs;
  loader().installQuake(FS, bytes);
  FS.syncfs(false, () => {});
  assert.notEqual(FS.syncfs, original);
  FS.syncfs(true, (err) => {
    assert.equal(err, null);
    order.push("main");
  });
  assert.deepEqual(order, ["persist", "populate"]);
  order.push("old files restored");
  finish(null);
  assert.deepEqual(order, [
    "persist",
    "populate",
    "old files restored",
    "preset",
    "main",
  ]);
  assert.equal(FS.syncfs, original);
});

test("Diablo continuation is active-time gated, bounded, never retries on later visits", () => {
  let presses = 0;
  const attempt = loader().diabloContinue(() => presses++);
  attempt.frame(10000, false);
  assert.equal(presses, 0);
  attempt.frame(100, true);
  attempt.frame(599, true);
  assert.equal(presses, 0);
  attempt.frame(600, true);
  assert.equal(presses, 1);
  attempt.frame(600, false);
  attempt.frame(1099, true);
  assert.equal(presses, 1);
  for (const time of [1100, 1600, 2100, 2600, 50000, 100000])
    attempt.frame(time, true);
  assert.equal(presses, 5);
  assert.equal(attempt.snapshot().state, "continue-requested");
});

test("manual Diablo input cancels remaining synthetic keys", () => {
  let presses = 0;
  const attempt = loader().diabloContinue(() => presses++);
  attempt.frame(0, true);
  attempt.frame(500, true);
  attempt.cancel();
  attempt.frame(10000, true);
  assert.equal(presses, 1);
  assert.equal(attempt.snapshot().state, "cancelled");
});

test("Doom injects native slot before callMain, or uses warp with no save", async () => {
  for (const save of [null, new Uint8Array([2, 91, 7])]) {
    const order = [],
      files = new Map();
    let args;
    const context = {
      document: { getElementById: () => ({}) },
      StartupSave: {
        load: async (game, file) => {
          assert.equal(game, "doom");
          assert.equal(file, "doomsav0.dsg");
          return save;
        },
      },
      requestAnimationFrame() {},
      addEventListener() {},
      console,
    };
    context.window = context;
    vm.runInNewContext(fs.readFileSync("web/doom-adapter.js", "utf8"), context);
    context.Module.FS = {
      mkdirTree(path) {
        assert.equal(path, "/presets");
      },
      writeFile(path, data) {
        files.set(path, data);
        order.push("write");
      },
    };
    context.Module.callMain = (value) => {
      args = [...value];
      order.push("main");
    };
    context.Module.ccall = () => 0;
    await context.Module.onRuntimeInitialized();
    if (save) {
      assert.deepEqual(order, ["write", "main"]);
      assert.equal(files.get("/presets/doomsav0.dsg"), save);
      assert.deepEqual(args.slice(-4), [
        "-savedir",
        "/presets",
        "-loadgame",
        "0",
      ]);
      assert.ok(!args.includes("-warp"));
    } else {
      assert.deepEqual(args.slice(-3), ["-warp", "1", "1"]);
      assert.equal(files.size, 0);
    }
  }
});

test("Diablo injects save bytes before init and emits bounded native key pairs only when active", async () => {
  for (const save of [null, new Uint8Array([17, 8, 3])]) {
    let worker,
      active = false;
    const messages = [];
    const context = {
      document: {
        getElementById: () => ({
          getContext: () => ({ save() {}, restore() {} }),
          addEventListener() {},
        }),
      },
      AudioContext: class {},
      Worker: class {
        constructor() {
          worker = this;
        }
        postMessage(message) {
          messages.push(message);
        }
      },
      Uint8Array,
      fetch: async () => ({
        ok: true,
        arrayBuffer: async () => new Uint8Array([42]).buffer,
      }),
      StartupSave: {
        ...loader(),
        load: async (game, file) => {
          assert.equal(game, "diablo");
          assert.equal(file, "spawn0.sv");
          return save;
        },
      },
      Clip: {
        frame() {},
        snapshot: () => ({ active }),
        install: async () => {},
        fail: (error) => {
          throw error;
        },
      },
      console,
    };
    vm.runInNewContext(
      fs.readFileSync("web/diablo-adapter.js", "utf8"),
      context,
    );
    await new Promise(setImmediate);
    assert.equal(messages.length, 1);
    assert.equal(messages[0].action, "init");
    assert.equal(messages[0].spawn, true);
    assert.equal(messages[0].files.get("spawn0.sv"), save ?? undefined);
    assert.deepEqual([...messages[0].files.get("spawn.mpq")], [42]);
    worker.onmessage({ data: { action: "loaded" } });
    const frame = (time) =>
      worker.onmessage({
        data: {
          action: "render",
          clipTime: time,
          clipFrames: time / 50,
          batch: { images: [], text: [] },
        },
      });
    frame(0);
    frame(500);
    assert.equal(messages.length, 1);
    active = true;
    for (const time of [500, 1000, 1500, 2000, 2500, 3000]) frame(time);
    const events = messages.slice(1);
    assert.equal(events.length, save ? 10 : 0);
    events.forEach((event, index) => {
      assert.equal(event.func, "DApi_Key");
      assert.deepEqual([...event.params], [index % 2, 0, 13]);
    });
  }
});
