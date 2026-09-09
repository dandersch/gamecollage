// Read-only telemetry for the exact shipped builds. No game binary patches.
(() => {
  const builds = {
    doom: [
      "doom.wasm",
      "51f6677f5374dfb94fb630b9864a66e480a9fb1d23d24b5417d9a1d7c7d5c1db",
    ],
    quake: [
      "qwasm-gl.wasm",
      "8406a96dfcf23894cfa45fe004c572752a984177c3ca9b6c46f1f83ffebc4885",
    ],
  };
  window.createChallengeTelemetry = async () => {
    await Promise.all(
      Object.entries(builds).map(async ([game, [file, expected]]) => {
        const response = await fetch(`/games/${game}/${file}`);
        if (!response.ok) throw Error(`Cannot verify ${game} build`);
        const digest = await crypto.subtle.digest(
          "SHA-256",
          await response.arrayBuffer(),
        );
        const hash = [...new Uint8Array(digest)]
          .map((b) => b.toString(16).padStart(2, "0"))
          .join("");
        if (hash !== expected)
          throw Error(
            `Unsupported ${game} build: telemetry addresses need revalidation`,
          );
      }),
    );
    const games = Object.fromEntries(
      ["doom", "quake"].map((id) => [
        id,
        document.getElementById(id).contentWindow,
      ]),
    );
    const events = [];
    // Retain the observer for the optional Neverball integration, without
    // requiring its iframe or loading any of its assets in the collage.
    const neverball = document.getElementById("neverball")?.contentWindow;
    const audio = neverball?.Neverball;
    const original = audio?.audioPlay;
    const observeAudio = function (name, data, volume) {
      if (neverball.Clip.snapshot().active) {
        if (name === "snd/coin.ogg") events.push("coin");
        if (name === "snd/goal.ogg") events.push("goal");
        if (/\/bump(?:lil|big)?\.ogg$/.test(name) && volume >= 0.25)
          events.push("bump");
        if (/\/(fall|time)\.ogg$/.test(name)) events.push("fail");
      }
      return original.apply(this, arguments);
    };
    return {
      start() {
        if (audio) audio.audioPlay = observeAudio;
      },
      dispose() {
        if (audio) audio.audioPlay = original;
      },
      sample(id) {
        if (id === "neverball")
          return { valid: true, events: events.splice(0) };
        const w = games[id],
          h = w.HEAP32;
        if (id === "doom") {
          const p = 0xec220,
            at = (offset) => h[(p + offset) >>> 2];
          const state = w.Clip.snapshot();
          return {
            valid:
              h[0xec1b4 >>> 2] === 0 && !h[0xec6b0 >>> 2] && !h[0xed288 >>> 2],
            level: h[0xec1f0 >>> 2],
            time: h[0xeef6c >>> 2],
            health: at(0x28),
            armor: at(0x2c),
            kills: at(0xd4),
            loot: at(0xd8),
            secrets: at(0xdc),
            ammo: [0, 1, 2, 3].map((i) => at(0xa4 + i * 4)),
            x: state.playerX / 65536,
            y: state.playerY / 65536,
          };
        }
        // Qwasm cl at 0x33030, stats at +0x1c. Source layout and validation in docs.
        const base = 0x33030,
          stat = (i) => h[((base + 0x1c) >>> 2) + i];
        const f = (offset) => w.HEAPF32[(base + offset) >>> 2];
        return {
          valid:
            stat(2) > 0 && !h[(base + 0x218) >>> 2] && !h[(base + 0x224) >>> 2],
          level: `${stat(11)}:${stat(12)}`,
          time: w.HEAPF64[(base + 0x230) >>> 3],
          health: stat(0),
          armor: stat(4),
          kills: stat(14),
          secrets: stat(13),
          totalSecrets: stat(11),
          totalKills: stat(12),
          ammo: [6, 7, 8, 9].map(stat),
          ground: !!h[(base + 0x21c) >>> 2],
          water: !!h[(base + 0x220) >>> 2],
          vz: f(0x1e8),
          speed: Math.hypot(f(0x1e0), f(0x1e4)),
        };
      },
    };
  };
})();
