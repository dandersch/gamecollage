# Diablo free-play integration

The fourth resident game is the existing [DiabloWeb](https://github.com/d07RiV/diabloweb)
shareware build, based on [d07RiV's Devilution fork](https://github.com/d07RiV/devilution).
Its generated Web Worker and WASM are unchanged. Only our surrounding JS is new.

Run `bash scripts/fetch-diablo.sh`; restart nothing except the browser page.
The existing Go static server serves every game file from `web/games/diablo`.
Exact checksums and original artifact URLs are in the script. Local sizes:

| File | Bytes |
| --- | ---: |
| `spawn.mpq` | 25,830,791 |
| `DiabloSpawn.wasm` | 1,381,584 |
| `game.worker.js` | 80,187 |

That's 27.3 MB / 26.0 MiB, excluding the small host adapters, not a RAM estimate.
The engine build specifies a 128 MiB initial linear-memory allocation.

## Playing and switching

Select Diablo or cycle to it with F1. Press Enter to dismiss the title, choose
Single Player, then start the shareware warrior. Click to move/attack; right
click casts the selected spell, I opens inventory, C opens character stats, and
1–8 use belt items. F1 remains reserved for the collage rather than Diablo help.
Mouse coordinates are converted from the scaled canvas to native 640×480.
This is a desktop mouse/keyboard adapter, not the upstream mobile touch UI.

The worker, character, and native in-memory files stay resident across switches.
We don't persist save files to IndexedDB or disk. A page reload starts fresh
unless an optional [startup save preset](startup-presets.md) is supplied.
No network game is supported; the upstream multiplayer connection is blocked.
Selecting a multiplayer path can produce an explicit unsupported-mode error.

Challenge mode remains on for the other three games. Diablo is never chosen as
an automatic destination, has no objective, and hides the challenge strip while
selected. Manual detours don't discard other games' challenge progress.

## How pause works

Unlike the other games, Diablo's simulation lives in a Web Worker. The deployed
worker invokes `DApi_Render(performance.now())` every 50 ms. That function both
simulates and draws; simply dropping render messages would leave the game running.

`diablo-worker.js` loads the unchanged worker with `importScripts`, after adding:

- A timer gate that skips callbacks while paused.
- A virtual `performance.now()` that excludes inactive time.
- A pause/resume message with an acknowledgement from the worker itself.
- Input/packet rejection while paused, and local mapping of its embedded WASM URL.

The iframe first sends held-input releases, then asks the worker to pause. Worker
message ordering ensures earlier input/render work precedes its acknowledgement.
The parent waits for that acknowledgement before finishing the switch. Audio is
handled by the iframe's WebAudio graph and suspended by the common bridge.
The wrapper does not synthesize Escape, destroy/restart the worker, save/load a
game, or patch WASM. Native menu state therefore survives too.

The adapter implements DiabloWeb's existing image/text batches and sound
create/play/stop/delete protocol, retaining the original 640×480 rendering.
Its stock worker owns all virtual files. Browser download dependencies end once
the initial MPQ and worker/WASM are loaded.

## Would challenge integration be straightforward?

**The host side is straightforward; reliable gameplay detection is not exposed
by this build yet.** Once the worker emits observations, adding a Diablo deck
and enabling it as a destination is small work. Worker messages are already the
right boundary, and lifecycle switching has been verified.

The existing public WASM exports are input/render/init/text/network operations,
not health, XP, gold, inventory, kills or dungeon-level getters. The worker emits
pixels/text, audio IDs, belt categories, save updates and the current save name;
these aren't a complete semantic gameplay API. The actual downloaded binary
has no `.debug_info` section. Reading the save file would be stale and isn't
needed for switching.

For the broader goal of portable challenges, the recommended first experiment
is to capture the WASM's imported `env.memory` inside the worker and discover
version-pinned field offsets, as with Quake. That layout discovery has **not**
been done. Health, XP, gold and dungeon level could enable useful first
challenges without rebuilding the native module. See
[portable challenge profiles](challenge-profiles.md) for the proposed format,
validation requirements and implementation sequence.

A small native telemetry export and rebuild remains a fallback if memory
observation proves impractical. Either approach would publish observations from
the worker after game ticks. Parsing visible text or recognizing sound IDs
could support limited experiments, but shouldn't be presented as reliable kill
or pickup detection. This is not a checkbox-only extension to the unchanged build.

## Verification

```sh
node --test scripts/*.test.cjs
go test ./...
go vet ./...
bash scripts/check-browser.sh
```

The worker unit test uses asymmetric clock jumps to check pause acknowledgements,
idempotent pause, input blocking and no catch-up. The challenge tests cover a
Diablo detour without observation/assignment or progress loss. The four-game
browser regression checks frozen worker frames/time/pixels, resumed clocks,
input/audio isolation and twelve F1 switches without reloading any iframe.
