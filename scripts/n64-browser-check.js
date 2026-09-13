// Run in the host after entering the collage, with challenge mode off.
(async () => {
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const assert = (ok, message) => {
    if (!ok) throw Error(message);
  };
  const order = [
    "doom",
    "quake",
    "diablo",
    ...N64_GAMES.map((game) => game.id),
  ];
  assert(N64_GAMES.length > 0, "Configure an N64 test ROM");
  for (const game of N64_GAMES) {
    const frame = document.getElementById(game.id),
      w = frame.contentWindow;
    await Collage.activate(game.id);
    await sleep(600);
    const initial = w.Clip.snapshot();
    await sleep(600);
    assert(
      w.Clip.snapshot().emulatorFrames > initial.emulatorFrames,
      "Active emulator must advance",
    );
    const key = (type, code = "KeyW", key = "w") =>
      w.document
        .querySelector("canvas")
        .dispatchEvent(new w.KeyboardEvent(type, { code, key, bubbles: true }));
    key("keydown");
    assert(
      w.Clip.snapshot().heldButtons.includes(19),
      "W must reach analog stick input",
    );
    await Collage.activate("doom");
    const frozen = w.Clip.snapshot();
    assert(
      frozen.heldButtons.length === 0 && frozen.heldKeys.length === 0,
      "Release held input on switch",
    );
    key("keydown");
    await sleep(800);
    const after = w.Clip.snapshot();
    assert(
      after.emulatorFrames === frozen.emulatorFrames,
      "Inactive emulated frames advanced",
    );
    assert(after.virtualTime === frozen.virtualTime, "Inactive clock advanced");
    assert(after.heldButtons.length === 0, "Inactive input reached emulator");
    assert(
      after.audio.length > 0 && after.audio.every((s) => s === "suspended"),
      "Inactive audio not suspended",
    );
    await Collage.activate(game.id);
    await sleep(400);
    assert(
      w.Clip.snapshot().emulatorFrames > frozen.emulatorFrames,
      "Emulator did not resume",
    );
    assert(
      w.Clip.snapshot().virtualTime - frozen.virtualTime < 1000,
      "Inactive time caught up",
    );
    assert(
      w.Clip.snapshot().audio.every((s) => s === "running"),
      "Audio did not resume",
    );
    assert(
      w.EJS_emulator.gameManager.supportsStates(),
      "Core must support savestates",
    );
    const resources = w.performance.getEntriesByType("resource").length;
    for (let i = 0; i < order.length * 2; i++) {
      const from = Collage.snapshot().current;
      const active = document.getElementById(from).contentWindow;
      active.document
        .querySelector("canvas")
        .dispatchEvent(
          new active.KeyboardEvent("keydown", {
            code: "F1",
            key: "F1",
            bubbles: true,
          }),
        );
      while (Collage.snapshot().busy) await sleep(10);
      assert(
        Collage.snapshot().current ===
          order[(order.indexOf(from) + 1) % order.length],
        "F1 order incorrect",
      );
      const games = Collage.snapshot().games;
      assert(
        games.filter((g) => g.active).length === 1,
        "Multiple active games",
      );
      assert(
        games.filter((g) => g.paused).length === games.length - 1,
        "Inactive game running",
      );
      assert(
        document.querySelectorAll("iframe.active").length === 1,
        "Multiple visible games",
      );
    }
    assert(frame.contentWindow === w, "Emulator reloaded");
    assert(
      w.performance.getEntriesByType("resource").length === resources,
      "Switch fetched emulator resources",
    );
  }
  return {
    result: "PASS",
    games: order,
    checks:
      "native frames frozen/resumed, virtual clock, input release/isolation, WebAudio, F1 order, one active frame, no emulator reload/fetch, savestate support",
  };
})();
