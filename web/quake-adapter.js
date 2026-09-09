// Adapter to the existing Qwasm distribution. No engine rebuild or binary patch.
(() => {
  const canvas = document.getElementById("canvas");
  const status = document.getElementById("status");
  const realNow = performance.now.bind(performance);
  const epoch = Date.now(),
    origin = realNow();
  let frozenAt = null,
    offset = 0,
    paused = false,
    warmFrames = 0;
  let preset = "none";
  const clock = () => (frozenAt ?? realNow()) - offset;
  Object.defineProperty(performance, "now", { value: clock });
  Date.now = () => Math.floor(epoch + clock() - origin);

  canvas.addEventListener("click", () => {
    if (Clip.snapshot().active && !document.pointerLockElement) {
      canvas
        .requestPointerLock()
        ?.catch((error) =>
          console.warn(
            "Mouse capture unavailable; keyboard controls still work",
            error,
          ),
        );
    }
  });
  window.Module = {
    canvas,
    arguments: ["-winsize", "960", "540", "+fov", "106.26", "+skill", "1"],
    locateFile: (name) => "/games/quake/" + name,
    preRun: [
      function () {
        // FS is already exposed by the stock launcher/runtime, not a new export.
        FS.createPreloadedFile(
          "/id1",
          "pak0.pak",
          "/games/quake/PAK0.PAK",
          true,
          true,
        );
        Module.addRunDependency("startup-save");
        StartupSave.load("quake", "collage.sav")
          .then((save) => {
            if (save) {
              StartupSave.installQuake(FS, save);
              Module.arguments.push("+load", "collage");
              preset = "load-requested";
            } else {
              Module.arguments.push("+map", "e1m1");
            }
            Module.removeRunDependency("startup-save");
          })
          .catch((error) => Clip.fail(error));
      },
    ],
    print: (text) => console.log(text),
    printErr: (text) => console.warn(text),
    onAbort: (reason) => Clip.fail(reason),
    setStatus: (text) => {
      status.textContent = text;
    },
    hideConsole() {
      status.textContent = "";
    },
    showConsole() {},
    setGamma(value) {
      canvas.style.filter = `brightness(${(1.35 - value) * 2})`;
    },
    captureMouse() {}, // Only capture in an explicit click, never at boot/switch.
    preMainLoop() {
      // Emscripten's standard hook gates the existing native frame function.
      // The scheduler stays alive; inactive engine simulation/rendering do not.
      if (paused) return false;
    },
    postMainLoop() {
      Clip.frame();
      // Startup frames spent waiting on IDBFS are not warmed gameplay frames.
      // Let the queued +load run before announcing a resident, frozen game.
      if (Module.restore_busy) return;
      if (++warmFrames === 6) {
        status.textContent = "";
        Clip.install({
          pause() {
            if (paused) return;
            frozenAt = realNow();
            paused = true;
          },
          resume() {
            if (!paused) return;
            offset += realNow() - frozenAt;
            frozenAt = null;
            paused = false;
          },
          snapshot() {
            return {
              paused,
              virtualTime: clock(),
              heapBytes: HEAPU8.length,
              preset,
            };
          },
        });
      }
    },
  };
})();
