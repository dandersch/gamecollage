# In-game events as clip-switch triggers

## Result: yes, and source changes are not always necessary

An actual experiment with this prototype observed Doom's kill counter change
from **0 to 1 after shooting a monster**, and switched from Doom to Neverball.
It read the already-running WASM memory and used the existing host activation
method. **No additional Doom source change, recompilation, memory write, or
binary patch was used for this experiment.** Stock `idclev12`, `iddqd`, and
`idkfa` cheats were used to reach a reproducible test encounter; the kill itself
was caused by firing the chaingun, not by modifying the counter.

The rule is off by default. After entering the collage, open **Info / log** and
check **Auto-switch: DOOM monster death → Neverball**. Wait for the status to
say **On**, then return to Doom and kill a monster. Uncheck it to stop; reloading
also resets it to off. No game rebuild or console command is needed.
Enabling verifies the WASM hash before observing memory; an unsupported build
leaves the checkbox off with an explanation. Historical kills do not trigger it.

## What made the no-rebuild experiment possible?

1. The game is in our same-origin iframe, so the host can access its JS runtime.
2. This Emscripten build exposes its linear memory as `HEAP32`.
3. The **existing binary retains DWARF debug metadata**. That identifies
   `players` at address `0xec220` and `player_s.killcount` at member offset
   `0xd4`. Player zero's signed 32-bit kill counter is therefore at `0xec2f4`.
4. The adapter already provides a `Module.postMainLoop` callback. A wrapper
   reads the counter after completed frames, not in the middle of a native
   update, and queues host activation for the next browser task.

These facts were inspected in the distributed artifact, using:

```sh
sha256sum web/games/doom/doom.wasm
llvm-dwarfdump --name=players web/games/doom/doom.wasm
llvm-dwarfdump --name=killcount web/games/doom/doom.wasm
```

`llvm-dwarfdump` is included under the Emscripten SDK's `upstream/bin` directory.
It can read the metadata even when the native source paths recorded in that
metadata do not exist on the inspecting machine.

**The address is not an API.** It is valid only for the checked binary below.
Changes to compiler options, source, toolchain, or link order can move it. A
stripped build might provide neither a field name nor a useful address.

## Original console experiment (alternative to the checkbox)

For manual investigation only, leave the UI checkbox off. Start a fresh
collage session and click Enter. Paste the following into the
**host page's** DevTools console, not an iframe console. This checks the binary
hash before using the address. It does not write to WASM memory.

```js
await (async () => {
  const expected = "51f6677f5374dfb94fb630b9864a66e480a9fb1d23d24b5417d9a1d7c7d5c1db";
  const response = await fetch("/games/doom/doom.wasm");
  if (!response.ok) throw Error("Cannot read Doom artifact");
  const digest = await crypto.subtle.digest("SHA-256", await response.arrayBuffer());
  const actual = [...new Uint8Array(digest)].map(b => b.toString(16).padStart(2, "0")).join("");
  if (actual !== expected) throw Error("Different Doom build: rediscover the counter address first");

  const doom = document.getElementById("doom").contentWindow;
  if (!doom.Clip.snapshot().ready) throw Error("Wait for Doom to finish loading");
  window.stopDoomKillObserver?.();
  const original = doom.Module.postMainLoop;
  const readKills = () => doom.HEAP32[0xec2f4 >>> 2];
  let previous = readKills(), stopped = false;

  doom.Module.postMainLoop = function (...args) {
    original.apply(this, args);
    const count = readKills();
    if (count > previous && Collage.snapshot().current === "doom") {
      console.info("Doom monster deaths", { before: previous, after: count });
      // Do not re-enter/pause the native runtime inside its own call stack.
      setTimeout(() => {
        const state = Collage.snapshot();
        if (!stopped && state.current === "doom" && !state.busy) {
          Collage.activate("neverball");
        }
      }, 0);
    }
    // A lower count after a level change/restart resets the baseline.
    previous = count;
  };
  window.stopDoomKillObserver = () => {
    stopped = true;
    doom.Module.postMainLoop = original;
    delete window.stopDoomKillObserver;
  };
  return "Watching Doom kills. Call stopDoomKillObserver() to stop.";
})();
```

Play Doom and kill a monster. The host switches to Neverball and freezes Doom
after that completed frame. F1 still follows the ordinary three-game cycle.
Stop the observer with `stopDoomKillObserver()` or reload the page. The console
prints the observed counter transition so it can be distinguished from a
manual switch. Multiple kills in one frame cause one switch, not a switch loop.

### What this event actually means

The verified code path is
[`P_DamageMobj` → `P_KillMobj`](https://github.com/cloudflare/doom-wasm/blob/65e0d3ae2ffa604155eebd96ed40da6567bd08f4/src/doom/p_inter.c).
`P_DamageMobj` calls `P_KillMobj` when a still-alive actor's health reaches zero.
`P_KillMobj` increments `killcount` for actors with `MF_COUNTKILL`.

In this single-player port that counter also counts qualifying deaths caused
by other monsters/environment. It does **not** mean "the player personally
killed any kind of enemy": actors without `MF_COUNTKILL` are excluded. It gives
no victim identity or death coordinates. A frame-level observer can aggregate
multiple deaths and cannot distinguish a counter reset-and-increase entirely
between samples. It is enough for this experiment, not a universal event API.

## More maintainable implementation with source access

For a durable semantic event, add a tiny hook at the death transition in
`P_KillMobj`. Check `MF_COUNTKILL`, whether the victim is a player, and optionally
`source && source->player`, depending on the intended definition. Record an
event with victim type, killer, game tick, and a per-session sequence number.
Drain it after `D_RunFrame` completes, then deliver it through the iframe bridge.

The host should validate origin and frame identity (as it already does for
readiness messages), require the source clip to still be active, deduplicate
events, and resolve simultaneous events/F1 input through its existing activation
guard. An optional rule can then route `doom.enemy-killed` to Neverball. Manual
input should win over a stale queued event. The game-specific detector and
host-owned switching rule should remain separate.

This can be a very small source patch, but it does require rebuilding Doom.
It is preferable to pinned memory offsets when you control the build and need
an exact event definition across versions.

## Options when native source is unavailable

| Available surface | What can work | Main limitation |
| --- | --- | --- |
| Existing event/log/JS callback | Subscribe or wrap the existing callback, parsing a documented message if necessary | Only events already surfaced by the build |
| Mod scripting or plugin API | Emit events from a mod, without changing the engine | Still needs a scripting interface and a way to get the event to the browser host |
| Exposed WASM memory | Watch a health/kill/score field as demonstrated above | Discovering and versioning the layout; pointer movement, counter resets, sampling |
| WASM instrumentation | Insert an import call or wrap an exported function | Export wrapping does not intercept internal direct WASM calls; rewriting/instrumenting stripped binaries is reverse-engineering work |
| Emulator-level inspection | Observe guest memory/registers or run breakpoints in a debugger | Depends on the emulator exposing those facilities; pause/mute APIs alone are insufficient |
| Audio/render observation | Recognize a death sound, HUD change, or screen pattern | Probabilistic, delayed, and vulnerable to occlusion/shared sounds; poor choice for exact enemy deaths |

DOS.Zone is powered by [js-dos](https://js-dos.com/). That makes emulator-level
integration worth exploring, but the existence of a playable page is not evidence
of an exposed semantic-event or guest-memory API. We have **not** verified such
hooks for its GTA3, CS1.6, Diablo, or Lego Island builds. Those need a separate
artifact/runtime investigation; this prototype does not claim they are supported.

## Conclusion

**Source is sufficient, not necessary.** We now have two distinct demonstrations:
Quake lifecycle integration using untouched existing browser binaries, and a
Doom death-trigger experiment reading an existing runtime field without another
engine rebuild. Neither implies that an arbitrary cross-origin game page can be
reliably controlled or that every stripped game exposes identifiable events.
