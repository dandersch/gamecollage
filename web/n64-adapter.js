// Pinned EmulatorJS 4.2.3 + Mupen64Plus-Next. No core modifications.
(() => {
  const params = new URLSearchParams(location.search);
  const status = document.getElementById("status");
  const realNow = performance.now.bind(performance);
  const epoch = Date.now(),
    origin = realNow();
  let frozenAt = null,
    offset = 0,
    paused = false,
    wasPaused = false;
  const clock = () => (frozenAt ?? realNow()) - offset;
  Object.defineProperty(performance, "now", { value: clock });
  Date.now = () => Math.floor(epoch + clock() - origin);
  const keys = {
    KeyX: 0,
    KeyC: 1,
    Enter: 3,
    ArrowUp: 4,
    ArrowDown: 5,
    ArrowLeft: 6,
    ArrowRight: 7,
    KeyQ: 10,
    KeyE: 11,
    KeyZ: 12,
    KeyD: 16,
    KeyA: 17,
    KeyS: 18,
    KeyW: 19,
    KeyL: 20,
    KeyJ: 21,
    KeyK: 22,
    KeyI: 23,
  };
  const held = new Set();
  for (const type of ["keydown", "keyup", "keypress"]) {
    window.addEventListener(
      type,
      (event) => {
        // The common bridge has already handled F1 and inactive input.
        event.preventDefault();
        event.stopImmediatePropagation();
        const button = keys[event.code];
        if (
          button === undefined ||
          type === "keypress" ||
          !window.EJS_emulator?.started
        )
          return;
        if (type === "keydown") held.add(button);
        else held.delete(button);
        EJS_emulator.gameManager.simulateInput(
          0,
          button,
          type === "keyup" ? 0 : button >= 16 ? 0x7fff : 1,
        );
      },
      true,
    );
  }
  window.EJS_player = "#game";
  window.EJS_core = "mupen64plus_next";
  window.EJS_pathtodata = "/games/emulatorjs/";
  window.EJS_gameUrl = params.get("rom");
  window.EJS_gameName = params.get("id") || "n64";
  window.EJS_loadStateURL = params.get("state") || undefined;
  // Start in EJS_ready so RetroArch configuration is set before core startup.
  window.EJS_startOnLoaded = false;
  window.EJS_threads = false;
  window.EJS_disableAutoLang = true;
  window.EJS_language = "en-US";
  window.EJS_noAutoFocus = true;
  window.EJS_disableLocalStorage = true;
  window.EJS_defaultOptions = {
    webgl2Enabled: "enabled",
    ejs_threads: "disabled",
  };
  window.EJS_Buttons = {
    playPause: false,
    restart: false,
    fullscreen: false,
    gamepad: false,
    netplay: false,
    exitEmulation: false,
    cheat: false,
    cacheManager: false,
  };
  window.EJS_onGameStart = () => {
    const emulator = EJS_emulator;
    // Deferred save/menu callbacks must not restart an inactive emulator.
    const play = emulator.play.bind(emulator);
    emulator.play = (...args) => {
      if (Clip.snapshot().active) play(...args);
    };
    status.textContent = "";
    emulator.canvas.tabIndex = 0;
    Clip.install({
      pause() {
        if (paused) return;
        wasPaused = emulator.paused;
        for (let button = 0; button < 24; button++)
          emulator.gameManager.simulateInput(0, button, 0);
        held.clear();
        emulator.pause();
        frozenAt = realNow();
        paused = true;
      },
      resume() {
        if (!paused) return;
        offset += realNow() - frozenAt;
        frozenAt = null;
        paused = false;
        if (!wasPaused) emulator.play();
      },
      snapshot() {
        return {
          paused,
          virtualTime: clock(),
          emulatorFrames: emulator.gameManager.functions.getFrameNum(),
          heldButtons: [...held],
          heapBytes: emulator.Module.HEAPU8.length,
        };
      },
    }).catch((error) => Clip.fail(error));
  };
  window.EJS_onExit = () =>
    Clip.fail("N64 emulator exited. Reload to restart.");
  window.EJS_ready = () => {
    const fail = EJS_emulator.startGameError.bind(EJS_emulator);
    EJS_emulator.startGameError = (message) => {
      fail(message);
      Clip.fail(message);
    };
    // Normalize the completed config immediately before native callMain.
    // Appending a duplicate option is unsafe: RetroArch rewrites/reorders it.
    const startGame = EJS_emulator.startGame.bind(EJS_emulator);
    EJS_emulator.startGame = (...args) => {
      const fs = EJS_emulator.gameManager.FS;
      const path = "/home/web_user/.config/retroarch/retroarch.cfg";
      const config = fs.readFile(path, { encoding: "utf8" });
      fs.writeFile(
        path,
        config.replace(/^\s*audio_latency\s*=.*$/gm, "") +
          "\naudio_latency = 128\n",
      );
      return startGame(...args);
    };
    EJS_emulator.startButtonClicked(
      document.querySelector(".ejs_start_button"),
    );
  };
  if (!params.get("rom")) {
    status.textContent = "No ROM configured. Add an entry to web/n64-games.js.";
    Clip.fail(status.textContent);
    return;
  }
  const script = document.createElement("script");
  script.src = "/games/emulatorjs/loader.js";
  script.onerror = () =>
    Clip.fail("N64 runtime missing. Run bash scripts/fetch-n64.sh.");
  document.head.appendChild(script);
})();
