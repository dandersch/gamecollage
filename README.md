# Game collage

Play scenes from different games back to back in one browser tab. Reach a
gameplay checkpoint to switch automatically or press **F1** to switch and
return without reloading.

## Cut across engines

[Record two installed games](docs/scenes.md#record-your-own-clips) from a
browser. Play a Godot firefight and a Unity duel on the desktop CPU, trim
each timeline and choose **Build both**. The compiler checks both clips
against the recorded frames and packs them into one offline HTML file.

Open the file, **Watch run** and steer to take over. **F1** switches games
without losing your place. Both games run translated machine code, including
their own physics workers. You can also [choose a frame or interval from
the command line](docs/scenes.md#build-and-recut). Support is limited to
specific Linux players and a subset of Godot 4 packs.

[Make two challenges from the same cuts](docs/scenes.md#make-a-two-round-challenge).
Watch a failed attempt rewind, then take over. In **On the Edge**, stay on
the island and land a double jump. **Power Play** reverses the order:
shoot down a drone, then grab the growth pickup. The games run the physics
and the collage checks the objectives. A move outside the captured paths
stops the attempt without changing the input or counting a loss.

## Extract a moment from a Unity release

[Build a playable cut without a game recipe](docs/unity.md#discover-a-unity-cut-without-a-recipe).
Five Linux Mono releases run in the same browser player. Start with a
two-second sample or [mark a longer interval](docs/unity.md#cut-a-later-movement-interval)
in your own recording. [Capture graphics](docs/unity.md#choose-graphics-for-movement-cuts)
to replay shaders, rebuild the scene from GPU meshes or use simple shapes
with measured colors. Press **Physics** to compare views and **F1** to
cycle through the games.

[Land RocketSlam from 50 metres](docs/unity.md#land-rocketslam). Coast into
the pad, rewind and hold **Space** to change the outcome. The compiled
Unity 6 game controls the descent and judges the landing.

[Capture the original scenes](docs/unity.md#capture-unity-6-graphics) from
RocketSlam and Bowling 3D. The same renderer attaches their meshes to live
physics. Choose **Remix** to compare views without restarting.

[Pair Bowling 3D with Don't Fall](docs/unity.md#pair-two-native-unity-versions).
Steer at any point in a throw, press **F1** to switch from Unity 6 to Unity
2022, then return to the same throw. Both Linux games run their own lifted
frame loop and physics.

[Lift Don't Fall's native simulation](docs/unity.md#lift-the-native-simulation).
Keep the marked ball on the island for seven seconds or start in wave two.
Unity's native frame loop and one job worker take turns in WebAssembly.
The browser follows Unity's camera and uses measured lighting on simplified
shapes. Switch to **Remix** without resetting the simulation.

[Play Kapara and Don't Fall in one offline HTML file](docs/unity.md). Start
mid-slalom, press **F1** to jump into an arena duel, then return to the
same bend. The browser runs gameplay bytecode from both Linux releases
with PhysX WebAssembly. Kapara can switch between the captured Unity
camera, mesh and material shading and a procedural remix without resetting
play. No Unity editor, project source or browser port is required.

## Cut a running Linux game into WebAssembly

[Build playable moments from Debian binaries](docs/native.md). The compiler
captures a running process, translates its machine code and keeps the parts
of memory and graphics resources reached in play. The browser runs the
game's simulation locally. Choose **Save collection offline** to keep the
collages in one HTML file, or press **M** during play to save just that
moment. Open the file offline and take a different path.

- **Land and roll** pairs Simutrans with Neverball. Click the grassy shore
  to raise terrain. The browser runs the original game's rendering workers
  [one at a time in a shared Wasm memory](docs/native.md#cooperative-workers).
- **Rolling start** and **Cut the corner** mix OpenMRac with Neverball
  and Neverputt. Start mid-race, steer through a bend and switch engines
  without reloading. WebGL 2 runs the racing game's own shaders and Web
  Audio changes the engine pitch as you drive.
- **On the money** and **Downhill** pair Neverball with Neverputt. The
  compiler translates the x86-64 desktop programs and replaces their
  OpenGL and sound calls with WebGL 2 and Web Audio. It doesn't use the
  upstream browser port.
- **Crossfire** and **Free fall** pair Freedoom with SDL Sopwith. The same
  software-rendered scenes build from **x86-64 or RV64** executables.

Each recipe describes how to reach the cuts and what to check against the
original games. The compiler supports a subset of Linux, SDL2, OpenGL and
OpenAL. Generated game code and assets stay out of Git.

## Find which game data a scene needs

[Trace reads through a Linux mount](docs/slicing.md#trace-game-data-without-an-engine-adapter)
and run the game again with only the captured pages. The same tool handles
loose files, packed archives and memory mappings. It reports missing ranges
so you can add another route without discarding earlier coverage.

[Trace OpenGL resources at draw time](docs/slicing.md#trace-opengl-resources-at-draw-time)
to distinguish what an engine preloads from what a scene uses. A second
run can withhold unreferenced texture uploads for a pixel comparison.
Or [rebuild selected frames in WebGL 2](docs/slicing.md#rebuild-selected-frames-in-webgl-2)
and step through individual draws, depth maps and color passes offline.
The same renderer can [reuse a frame's resources during live gameplay](docs/slicing.md#play-with-reconstructed-graphics).
Switch from Kapara's Unity obstacle course to OpenMRac's speedway, or
from the race to Neverball. All three games accept new input offline.

## Build a collage from installed games

[Build two playable collages](docs/slicing.md) from your copies of Cruelty
Squad and Deus Ex (2000). **After hours** pairs Paradise with Liberty Island;
**Orientation** pairs UNATCO Training with Pharmakokinetiks. The compiler
plays each route, records the resources used and tests a smaller build in a
fresh browser. The resulting static site runs locally in the browser. Keep
it private: it contains game data. No source installation is needed to play.

For other compatible Godot 3 exports, try [finding the player from inputs
alone](docs/slicing.md#find-the-player-from-inputs-alone). The compiler can
draft a pair of walking checkpoints from two PCKs. Each new engine still
needs a compatible browser runtime and an adapter.

## Run whole games together

The default Go server hosts **Chocolate Doom + Quake + Diablo**, three native games
ported to WebAssembly. All boot once into persistent same-origin iframes. **F1**
switches which game is visible, audible, and accepts input. Switching never
replaces a document, reconstructs a WASM module, or saves/loads game state.
F1 cycles Doom → Quake → Diablo → Doom; the compact toolbar selects any game
directly. The rest of the viewport is the game. Controls and diagnostics are
under **Info / log**.

**N64 emulation is also integrated:** [add a ROM](docs/n64.md) using
`web/n64-games.js`, with no game-specific build. Super Mario 64 is configured
after Diablo in the F1 cycle; supply your own ROM or configure the bundled
homebrew controller test instead. N64 entries are free-play
only; each additional ROM gets its own resident emulator.

**Challenge mode is on by default.** Complete a randomized objective to switch
to a random different game with a fresh challenge. The toolbar checkbox turns
it off for free play. A compact challenge strip shows the objective, progress,
and session tally; **Redraw** replaces a task without resetting the game.
See [challenge mode](docs/challenge-mode.md) for the 10 enabled tasks, detection details,
and limitations, or [the original event-trigger investigation](docs/event-triggers.md).
**Diablo is free-play only:** it is never selected by the challenge relay, and
visiting it manually hides the challenge strip without discarding other tasks.

Neverball is disabled in the whole-game server. Its integration,
four challenge definitions, and historical notes below remain for later reuse.
The active challenge circuit is Doom ↔ Quake, with randomized objectives.

Optional [startup save presets](docs/startup-presets.md) can replace fresh starts
without rebuilding. Supply native save files; no presets are bundled yet.
Diablo uses a bounded, best-effort menu continuation attempt rather than a
native load command. Presets are not reloaded on switches or new challenges.

## Share a playable Doom moment

During a live level, click **Capture moment**, then **Copy link**. Anyone with
access to the same server can open it and click **Play moment**. **Restart
moment** returns to the latest capture or shared save in free play. It clears
active challenges. Neither action reloads the running engine.

Rebuild Doom with `bash scripts/build-doom.sh` if you have an older build.
The snapshot uses Doom's native save format, including player, world and level
state. It isn't a frame-exact replay: random sequences and monster targeting
can change. The recipient still loads the full game. The Go server keeps the
last 128 distinct saves in memory until restart. Anyone with a link can read
the save. Use this on a trusted server with trusted players only: the server
checks size, header and end marker, not the full native save contents.

**Info / log** counts unique WAD entries requested since boot or the latest
restore. Inspect `document.getElementById("doom").contentWindow.Module.lumps`
for their indices, names and byte sizes in first-access order. This includes
preloads and cache lookups, and misses assets used through existing pointers.
It measures one playthrough, not everything a player might need.

## Standalone browser experiments

These launch separately from the collage. Both still need your game files.
Keep the servers private: their clients can download the original game data.
See [building playable slices](docs/slicing.md) to trace a scene and package
it without the rest of the campaign.

**Cruelty Squad** boots straight into the first mission using Godot 3.5.2's
WebAssembly runtime. The script links the original pack without modifying it.
Keep it in place. The browser loads about 510 MiB of game data on first use.
Click the canvas for mouse capture. Steam achievements are unavailable, and
Godot reports a navigation mesh warning on this map.

```sh
bash scripts/prepare-cruelty-squad.sh '/path/to/Cruelty Squad/crueltysquad.pck'
go run . -addr 127.0.0.1:8081 -dir .cache/cruelty-squad
```

**Deus Ex (2000)** uses [Rydgel's browser runtime](https://github.com/Rydgel/deus_ex_web)
to execute the installed game's UnrealScript. Use Node 22.12+ and Rust with
rustup. Run in a separate checkout outside `.cache` (the dev server excludes
that directory). The default page starts the original intro. Open `/?debug=1`
on the same server to start Training and choose a map from the toolbar.

```sh
git clone https://github.com/Rydgel/deus_ex_web.git
cd deus_ex_web
git checkout 8ce96b398852ca28359934ae725ac0ddf0c9c678
rustup target add wasm32-unknown-unknown
npm ci --ignore-scripts
DEUS_EX_GAME_DIR='/path/to/Deus Ex' npm run dev
```

## Run

Prerequisites: Go 1.22+, Bash, Git, curl, unzip, Python 3, a C build toolchain,
autoconf, automake, and pkg-config. On Debian/Ubuntu the Doom configure script
also needs the SDL development packages:

```sh
sudo apt-get install build-essential autoconf automake pkg-config python3 \
  git curl unzip p7zip-full libsdl2-dev libsdl2-mixer-dev libsdl2-net-dev
bash scripts/build-doom.sh
bash scripts/fetch-quake.sh
bash scripts/fetch-diablo.sh
bash scripts/fetch-n64.sh
go run .
```

Open `http://localhost:8080` when running on your own machine. `PORT` changes the
default port; `go run . -addr :9000 -dir web` also works. No npm dependencies,
database, WebSocket server, or special isolation headers are needed to run it.

The Doom script installs pinned Emscripten 3.1.51 into `.cache/doom-build`, builds
the pinned engine revision with `patches/doom-lifecycle.patch`, and verifies the
shareware v1.9 WAD checksum. The cache is disposable and the script resets its
own source checkout; do not keep personal edits there. Allow several minutes
and considerably more disk space for the toolchain than for the game itself.

Neverball uses the **unchanged official deployed JS/WASM/data binaries**, plus
the Easy level pack. Its fetch script verifies SHA-256 checksums. The upstream
deployment URLs are mutable: if upstream replaces them, fetching fails rather
than silently selecting another build. Retain `web/games/neverball` for offline
reproducibility. To rebuild Neverball itself, follow its
[official Emscripten workflow](https://github.com/Neverball/neverball/blob/master/.github/workflows/web-deploy.yml)
(Emscripten 3.1.65, gl4es, native SOL generation, then
`make -f emscripten/ball.mk BUILD=release`). Rebuilt artifacts must be verified
with this adapter before updating the checksums.

Quake uses **unchanged Qwasm WebGL binaries** and the full Quake 1.06 shareware
episode, starting at E1M1. `fetch-quake.sh` downloads and checksum-verifies the
existing JS/WASM/data, then extracts the original `quake106.zip` archive with
7z. No Quake source checkout, compiler, engine patch, or binary rewriting is
involved. The deployed artifact URLs are mutable, so retain the checked files.

Diablo uses **unchanged DiabloWeb shareware WASM and its deployed worker**,
plus the processed `spawn.mpq` archive. `fetch-diablo.sh` downloads and verifies
all three files. No native rebuild or generated-worker edits are needed. Its
wrapper gates worker timers and rebases time, while the iframe implements the
upstream canvas/audio/input protocol. See [Diablo integration](docs/diablo.md),
including the assessment of adding gameplay challenges later.

Generated game files and toolchains are deliberately not in Git. Approximate
uncompressed runtime payloads are **11.8 MB Doom + 34.1 MB Neverball + 20.2 MB Quake + 27.3 MB Diablo**, including
assets; these are not memory-use or compressed-transfer measurements. Once
loaded, switching fetches no resources. Neverball currently opens the first
Easy level in standalone mode; Doom opens E1M1.

### Amp portal

```sh
go build -o collage .
amp orb service start collage --command './collage' --port 8080 --portal \
  --title 'Game collage'
```

Use the portal URL printed by that command. The service is supervised. After
changing Go code, rebuild and run `amp orb service restart collage`. Changes to
static files require only a browser reload (which intentionally starts a new
session). The server serves `web/` and the `/moments` save API.

## Try it

1. Wait for all runtimes, then click **Enter the collage** to unlock audio.
   Complete the displayed challenge to jump automatically, or uncheck
   **Challenge mode** to follow the manual-switch checks below.
2. Move around or fire in Doom. Hold a movement key and press **F1**.
3. Move or jump in Quake.
4. Press **F1** again to enter Diablo, and again for Doom.
   Doom resumes where it was, without the movement key stuck.
5. Repeat: inactive games freeze and resume without catching up elapsed time.

You can also click the game cards or the switch button. In Doom: W/S move,
A/D strafe, O/P or left/right arrows turn, Space fires, E uses, Shift runs.
Esc opens each game's own menu. A game's manual pause/menu state is retained;
the host does not toggle its pause-menu key.
Quake: W/S move, A/D strafe, arrows turn, Ctrl fires, Space jumps. Click the
Quake canvas to capture the mouse. Switching releases capture; click again on
return if you want mouse-look. Keyboard controls do not require capture.
Diablo: press Enter to dismiss the title, choose **Single Player**, then start
the shareware warrior. Left-click to move/attack, right-click to cast, I opens
inventory, C opens character stats, and 1–8 use belt items. Native saves remain
in the worker's in-memory filesystem, not across browser reloads.

## Lifecycle design

- `web/host.js`: owns activation, visibility, focus, and bounded switch logs.
- `web/bridge.js`: one per iframe; the common `Clip.install({pause, resume,
  snapshot})` boundary. Capture listeners intercept F1 before the game, gate
  inactive input, and synthesize releases before deactivation. AudioContext
  construction/resume is intercepted before either engine loads. Inactive
  contexts are suspended, preserving sound playback position as well as muting.
- `web/doom-adapter.js` + the small C patch: drain SDL release events, gate the
  simulation/render callback, and freeze/rebase the 35 Hz game clock. Runtime
  single-player waiting/wipes yield instead of retaining an asynchronous stack
  across switches. The lightweight browser scheduler callback remains alive
  but immediately returns while paused. No inactive game ticks or rendering.
- `web/neverball-adapter.js`: uses the existing main-loop pause/resume exports.
  A frame-local virtual `performance.now()` freezes SDL time; this prevents
  catch-up even for sub-second switches. Its native JS audio ABI is implemented
  with WebAudio buffers (music too), so suspension freezes the whole audio graph.
  Host-internal blur is intercepted before SDL can translate it into a native
  pause-menu request. F1 therefore unfreezes live gameplay; a deliberate Escape
  pause remains paused. Losing the actual browser window still pauses normally.
  No Neverball engine source or generated runtime is patched.
- `web/quake-adapter.js`: supplies the stock launcher's Module/FS callbacks and
  uses Emscripten's existing `preMainLoop` hook to skip inactive native frames.
  Frame-local performance/wall clocks stop while inactive. Shared bridge input
  release and AudioContext suspension work without game-specific engine exports.
  SDL closes an audio format-probe context during startup; the common bridge
  unregisters it before managing the actual playback context.
- `web/diablo-adapter.js` + `diablo-worker.js`: retains the WASM and virtual files
  in a Web Worker. A pause acknowledgement orders preceding input/render messages
  before host activation finishes. The 50 ms native render/simulation timer is
  gated; its clock excludes inactive time. The iframe owns canvas rendering and
  WebAudio, so the common bridge handles visibility, focus and audio suspension.

Quake is the **no-source-build integration proof**: we inspected its public
launcher and generated JS interface, but the adapter does not need native source
or native symbol names. This is not the same as embedding an arbitrary remote
site: cross-origin iframe isolation would prevent these hooks. We self-host the
existing artifacts so they can cooperate with the host.

This is deliberately **not** a universal "pause any WASM" mechanism. Each
engine needs a lifecycle adapter and a compatible clock/input boundary.
Separate iframes isolate JS globals and canvases, not OS processes or threads;
an expensive main-thread frame can delay the host. They are trusted same-origin
games, not a security sandbox for untrusted content.

## Diagnostics and verification

```sh
go test ./...
node --test scripts/*.test.cjs
# With the server running and agent-browser installed:
bash scripts/check-browser.sh
```

The browser check verifies active Doom simulation and native player movement,
input release, frozen inactive Doom tics, frozen Neverball/Quake time/main loops,
frozen Diablo worker frames/time/pixels and clock rebasing on return,
exclusive audio-context state and visible frame, ordered F1 switching twelve times, stable
iframe documents, and no resource fetches during switching. It uses synthetic
keys for repeatability; ordinary browser keyboard F1 is also tested manually.

In DevTools:

```js
Collage.snapshot() // ready/active/paused, game tics or frame count, audio states
Collage.logs       // last 200 switch measurements
```

The UI and console report **host activation time / next host animation callback**.
These include lifecycle calls, not just changing CSS. They are not GPU completion
or input-to-photon measurements. Neverball's first scene is warmed before Ready.
Software rendering in a headless orb is much slower than normal GPU-backed
desktop rendering; evaluate perceived latency in your browser.

## Deliberate limitations

- Desktop keyboard/mouse prototype. Gamepad polling is disabled so it cannot
  bypass focus isolation. Touch, pointer-lock transitions, and mobile are not
  validated. Doom mouse input and music are disabled; Doom SFX and Neverball
  music/SFX are enabled.
- No persistence guarantee across page reloads. The requirement here is live
  in-memory state during switching, not an external save-state format.
- Audio requires a browser user gesture. Testing checks actual AudioContext
  states, not a microphone recording or perceptual silence test.
- Game exit is reported as a runtime error, not an automatic reload. This
  prototype does not attempt recovery from WebGL context loss or WASM failure.
- Download/source availability and asset redistribution terms remain upstream
  concerns. This is the requested personal proof of concept, not a distribution
  or licensing clearance.

## Upstream attribution

- [Cloudflare doom-wasm](https://github.com/cloudflare/doom-wasm/tree/65e0d3ae2ffa604155eebd96ed40da6567bd08f4):
  Chocolate Doom, GPLv2. The shareware Doom v1.9 WAD is separate proprietary id
  Software game data, not covered by the engine GPL. URLs and hashes are in
  `scripts/build-doom.sh`.
- [Neverball](https://github.com/Neverball/neverball) and its
  [official browser build](https://play.neverball.org/): GPLv2-or-later with
  [asset/library exceptions](https://github.com/Neverball/neverball/blob/master/LICENSE.md).
  Runtime binaries captured September 7, 2026; exact content hashes in
  `scripts/fetch-neverball.sh`. The audio adapter follows the upstream native
  audio ABI; the original launcher is not embedded.
- [Qwasm](https://github.com/GMH-Code/Qwasm), by Gregory Maynard-Hoare, and its
  [deployed launcher](https://qwasm.m-h.org.uk/): GPL Quake engine, separate
  proprietary id Software shareware data. Runtime captured September 8, 2026;
  exact hashes and download origins are in `scripts/fetch-quake.sh`.
  Quake's shareware license restricts redistribution of extracted assets; the
  personal PoC requested here is not permission for public redistribution.
- [DiabloWeb](https://github.com/d07RiV/diabloweb), by d07RiV, and its
  [Devilution fork](https://github.com/d07RiV/devilution): existing browser
  shareware build, with Blizzard's proprietary Diablo assets. Captured artifacts
  and hashes are recorded in `scripts/fetch-diablo.sh`. This is a personal PoC,
  not a redistribution clearance. Multiplayer is not supported by this host.
