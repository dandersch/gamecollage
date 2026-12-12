(() => {
  "use strict";
  const canvas = document.getElementById("canvas");
  const status = document.getElementById("status");
  let ready = false;
  let paused = false;
  let renderedFrames = 0;

  function fail(message) {
    status.textContent = message;
    console.error(message);
    window.Clip?.fail(message);
  }

  function invoke(name) {
    if (!ready) return 0;
    return window.Module.ccall(name, "number", [], []);
  }

  window.Module = {
    noInitialRun: true,
    lumps: [],
    canvas,
    postMainLoop() {
      renderedFrames++;
      Clip.frame();
    },
    locateFile(path) {
      return `/games/doom/${path === "websockets-doom.wasm" ? "doom.wasm" : path}`;
    },
    preRun() {
      window.Module.FS.createPreloadedFile(
        "",
        "doom1.wad",
        "/games/doom/doom1.wad",
        true,
        true,
      );
      window.Module.FS.createPreloadedFile(
        "",
        "default.cfg",
        "/games/doom/default.cfg",
        true,
        true,
      );
    },
    async onRuntimeInitialized() {
      try {
        const save = await StartupSave.load("doom", "doomsav0.dsg");
        if (save) {
          Module.FS.mkdirTree("/presets");
          Module.FS.writeFile("/presets/doomsav0.dsg", save);
        }
        window.Module.callMain([
          "-iwad",
          "doom1.wad",
          "-window",
          "-nogui",
          "-nomusic",
          "-nomouse",
          "-config",
          "default.cfg",
          ...(save
            ? ["-savedir", "/presets", "-loadgame", "0"]
            : ["-warp", "1", "1"]),
        ]);
        ready = true;
        const awaitMainLoop = () => {
          if (!invoke("Doom_ClipReady") || renderedFrames < 3)
            return requestAnimationFrame(awaitMainLoop);
          status.textContent = "";
          window.Doom = {
            capture() {
              if (!invoke("Doom_ClipCapture"))
                throw Error("Capture during a live Doom level.");
              return Module.FS.readFile("/moment.dsg");
            },
            restore(bytes) {
              Module.FS.writeFile("/moment.dsg", bytes);
              invoke("Doom_ClipRestore");
              canvas.focus();
            },
            stats() {
              invoke("Doom_ClipStats");
              return Module.clipStats;
            },
          };
          window.Clip.install({
            pause() {
              if (!paused) {
                invoke("Doom_ClipPause");
                paused = true;
              }
            },
            resume() {
              if (paused) {
                invoke("Doom_ClipResume");
                paused = false;
                canvas.focus();
              }
            },
            snapshot() {
              return {
                gameTic: invoke("Doom_ClipGameTic"),
                preset: save ? "load-requested" : "none",
                paused,
                playerX: invoke("Doom_ClipPlayerX"),
                playerY: invoke("Doom_ClipPlayerY"),
              };
            },
          });
        };
        awaitMainLoop();
      } catch (error) {
        fail(`Doom failed: ${error.message || error}`);
      }
    },
    monitorRunDependencies(left) {
      status.textContent = left ? `Loading Doom (${left})…` : "Starting Doom…";
    },
    print(text) {
      console.log(text);
    },
    printErr(text) {
      console.error(text);
    },
    onAbort(reason) {
      fail(`Doom aborted: ${reason}`);
    },
  };
  window.addEventListener("error", (event) => {
    if (!ready) fail(`Doom failed: ${event.message}`);
  });
})();
