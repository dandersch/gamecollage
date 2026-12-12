// Executed in the host by scripts/check-browser.sh. No test-only game behavior.
(async () => {
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const assert = (ok, message) => {
    if (!ok) throw Error(message);
  };
  const games = () => Collage.snapshot().games;
  assert(!document.getElementById("neverball"), "Neverball must not load");
  assert(games().length === 3 + N64_GAMES.length, "Configured resident games expected");
  const refs = [...document.querySelectorAll("iframe")].map(
    (f) => f.contentDocument,
  );
  const resources = refs.map(
    (d) => d.defaultView.performance.getEntriesByType("resource").length,
  );
  const send = (id, type, code, key, keyCode) => {
    const w = document.getElementById(id).contentWindow;
    w.document.querySelector("canvas").dispatchEvent(
      new w.KeyboardEvent(type, {
        code,
        key,
        keyCode,
        which: keyCode,
        bubbles: true,
      }),
    );
  };
  await Collage.activate("doom");
  await sleep(500);
  const tic = games()[0].gameTic;
  await sleep(600);
  assert(games()[0].gameTic > tic, "Doom must simulate while active");
  const position = games()[0];
  send("doom", "keydown", "KeyW", "w", 87);
  await sleep(250);
  assert(games()[0].heldKeys.includes("KeyW"), "Active key must be received");
  assert(
    games()[0].playerX !== position.playerX ||
      games()[0].playerY !== position.playerY,
    "Active key must move the native Doom player",
  );
  await Collage.activate("quake");
  assert(games()[0].heldKeys.length === 0, "Switch must release held keys");
  const frozenTic = games()[0].gameTic;
  await sleep(2000);
  assert(games()[0].gameTic === frozenTic, "Inactive Doom tics advanced");
  send("doom", "keydown", "KeyW", "w", 87);
  assert(games()[0].heldKeys.length === 0, "Inactive input reached bridge");
  await Collage.activate("doom");
  // Let native movement inertia settle before checking for stuck input.
  await sleep(2000);
  const settled = games()[0];
  await sleep(500);
  assert(
    games()[0].playerX === settled.playerX &&
      games()[0].playerY === settled.playerY,
    "Doom continued moving after held-key release",
  );
  document.getElementById("capture").click();
  for (let i = 0; i < 100 && document.getElementById("capture").disabled; i++)
    await sleep(50);
  const link = new URL(document.getElementById("moment-url").value);
  const response = await fetch(`/moments/${link.searchParams.get("moment")}`);
  assert(response.ok, "Shared Doom save must be available");
  const bytes = new Uint8Array(await response.arrayBuffer());
  const saved = document.getElementById("doom").contentWindow.Module.FS.readFile("/moment.dsg");
  assert(
    bytes.length === saved.length && bytes.every((b, i) => b === saved[i]),
    "Shared save differs from native capture",
  );
  send("doom", "keydown", "KeyS", "s", 83);
  await sleep(350);
  send("doom", "keyup", "KeyS", "s", 83);
  assert(games()[0].playerY !== settled.playerY, "Must move away before restart");
  document.getElementById("restart").click();
  assert(
    games()[0].playerX === settled.playerX && games()[0].playerY === settled.playerY,
    "Restart must restore the captured position",
  );
  await Collage.activate("quake");
  const quakeFrames = games()[1].frames;
  await sleep(600);
  assert(games()[1].frames > quakeFrames, "Quake must run while active");
  send("quake", "keydown", "KeyW", "w", 87);
  await sleep(200);
  await Collage.activate("doom");
  const frozenQuake = games()[1];
  await sleep(1500);
  assert(
    games()[1].frames === frozenQuake.frames,
    "Inactive Quake ran a frame",
  );
  assert(
    games()[1].virtualTime === frozenQuake.virtualTime,
    "Inactive Quake clock advanced",
  );
  assert(games()[1].heldKeys.length === 0, "Quake held input was not released");
  await Collage.activate("diablo");
  const diablo = document.getElementById("diablo").contentWindow;
  const diabloFrames = games()[2].workerFrames;
  await sleep(250);
  assert(
    games()[2].workerFrames > diabloFrames,
    "Diablo worker must run while active",
  );
  send("diablo", "keydown", "ShiftLeft", "Shift", 16);
  await Collage.activate("doom");
  const frozenDiablo = games()[2];
  const canvas = diablo.document.querySelector("canvas");
  const pixels = canvas.toDataURL();
  send("diablo", "keydown", "Enter", "Enter", 13);
  await sleep(1500);
  assert(games()[2].heldKeys.length === 0, "Diablo input isolation failed");
  assert(
    games()[2].workerFrames === frozenDiablo.workerFrames,
    "Inactive Diablo worker advanced",
  );
  assert(
    games()[2].virtualTime === frozenDiablo.virtualTime,
    "Inactive Diablo clock advanced",
  );
  assert(canvas.toDataURL() === pixels, "Inactive Diablo image changed");
  await Collage.activate("diablo");
  await sleep(250);
  assert(
    games()[2].workerFrames > frozenDiablo.workerFrames,
    "Diablo did not resume",
  );
  assert(
    games()[2].virtualTime - frozenDiablo.virtualTime < 1000,
    "Diablo caught up inactive time",
  );
  await Collage.activate("doom");
  for (let i = 0; i < 12; i++) {
    // F1 dispatched inside the focused game, not the host document.
    const from = Collage.snapshot().current;
    send(from, "keydown", "F1", "F1", 112);
    while (Collage.snapshot().busy) await sleep(10);
    const order = ["doom", "quake", "diablo", ...N64_GAMES.map(game => game.id)];
    assert(
      Collage.snapshot().current ===
        order[(order.indexOf(from) + 1) % order.length],
      "F1 did not cycle in order",
    );
    const state = games();
    assert(
      state.filter((g) => g.active).length === 1,
      "Exactly one active runtime",
    );
    assert(
      state.filter((g) => g.paused).length === state.length - 1,
      "All inactive runtimes must be paused",
    );
    for (const g of state)
      assert(
        g.audio.every((s) => s === (g.active ? "running" : "suspended")),
        "Audio isolation failed",
      );
    assert(
      document.querySelectorAll("iframe.active").length === 1,
      "Exactly one visible frame",
    );
    await sleep(100);
  }
  [...document.querySelectorAll("iframe")].forEach((f, i) => {
    assert(f.contentDocument === refs[i], "A game document was replaced");
    assert(
      f.contentWindow.performance.getEntriesByType("resource").length ===
        resources[i],
      "Switching fetched resources",
    );
  });
  return {
    result: "PASS",
    checks:
      "configured resident engines, Neverball absent, active simulation, frozen inactive tics/clock/loop including Diablo worker and pixels, held-key release, inactive input blocking, ordered F1 x12, exclusive visibility/audio, same documents, no new resource loads",
    logs: Collage.logs.slice(-12),
  };
})();
