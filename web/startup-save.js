// Optional, immutable server-side presets. No challenge format or persistence.
(() => {
  window.StartupSave = {
    async load(game, filename) {
      const url = `/presets/${game}/${filename}`;
      const response = await fetch(url, { cache: "no-store" });
      if (response.status === 404) return null;
      if (!response.ok) throw Error(`${url}: HTTP ${response.status}`);
      const bytes = new Uint8Array(await response.arrayBuffer());
      if (!bytes.length) throw Error(`${url}: empty save file`);
      console.info("[collage preset] fetched", url, bytes.length);
      return bytes;
    },
    // Qwasm mounts /qwasm inside main and waits for restore_busy. Inject only
    // after IDBFS population, before its callback releases that startup gate.
    installQuake(FS, bytes) {
      const syncfs = FS.syncfs;
      FS.syncfs = function (populate, callback) {
        if (populate !== true) return syncfs.apply(this, arguments);
        FS.syncfs = syncfs;
        return syncfs.call(this, true, (error) => {
          FS.mkdirTree("/qwasm/id1");
          FS.writeFile("/qwasm/id1/collage.sav", bytes);
          console.info("[collage preset] Quake save installed");
          callback(error);
        });
      };
    },
    // DiabloWeb has no load export. Best-effort intro/title → Single Player → sole
    // hero → Load Game. Bounded, active-frame driven, cancelled by user input.
    // This requests continuation; it does not prove the native save loaded.
    diabloContinue(pressEnter) {
      let presses = 0,
        next = null,
        cancelled = false;
      return {
        frame(time, active) {
          if (!active || cancelled || presses === 5) return;
          if (next === null) next = time + 500;
          if (time < next) return;
          presses++;
          next = time + 500;
          pressEnter();
        },
        cancel() {
          cancelled = true;
        },
        snapshot() {
          return {
            presses,
            state: cancelled
              ? "cancelled"
              : presses === 5
                ? "continue-requested"
                : "pending",
          };
        },
      };
    },
  };
})();
