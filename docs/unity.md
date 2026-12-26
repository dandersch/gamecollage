# Play two compiled Unity games in one offline file

Press **F1** or click the other game's name to switch. Each game keeps
its own paused physics scene. Both run code from the original Linux Mono
releases in one browser tab, without the Unity player or project source.

| Release | Unity | Gameplay slice | Clock |
| --- | --- | --- | --- |
| [Kapara v0.0.5](https://github.com/gioragutt/unity-kapara-game/releases/tag/v0.0.5) | 2018.2.3f1, 32-bit | 15 methods, 268 CIL instructions | 100 Hz FixedUpdate |
| [Don't Fall v1.1](https://github.com/MohammadGhaderi0/Don-t-fall/releases/tag/v1.1) | 2022.3.5f1, 64-bit | 33 methods, 1,047 CIL instructions | 50 Hz Update |

In **Kapara**, you move forward automatically. From **First gates**, let
the cube pass the first opening, then tap **D** or **→** briefly to
move right. Use **A** or **←** to go left. **Slalom** starts 5.6 seconds
later, already sliding left. Tap right as the road bends back. With graphics
capture enabled, **Remix** switches to the wider neon view and **Original**
returns to the captured camera. Both views share the same running game.

In **Don't Fall**, choose **First clash** for the opening duel or **Power
play** to start 6.1 seconds later. Let the blue ball coast into the gold
diamond. Try again holding **S** to see how the encounter changes.

- Roll with **W/S** or **↑/↓**. Turn the camera and steering direction with
  **A/D** or **←/→**. You can also hold the on-screen controls.
- Press **Space** to pause or resume and **R** to reset the selected moment.
- Press **M** or choose **Save moment** to download just the active game.
  Open the HTML in a WebGL 2 browser. **Saved** starts at your cut, and both
  original starts remain available. Saving again replaces the saved slot
  in the new file.

## Reproduce the cut

Run from the repository root on x86-64 Linux with Python 3.10+, Node.js
22+, npm and Mono. The following Debian setup uses pinned, SHA-256
checked releases. Capture executes each game headlessly in temporary
directories; only run a player you trust.

```sh
sudo dpkg --add-architecture i386
sudo apt-get update
sudo apt-get install xvfb xauth libgl1:i386 libgl1-mesa-dri:i386 libxrandr2:i386 \
  libxcursor1:i386 libxi6:i386 libxinerama1:i386 libasound2t64:i386
sudo apt-get install curl mono-mcs libmono-cecil-private-cil libmono-system-json4.0-cil lib32stdc++6 unar
npm install --prefix .cache/unity/deps --ignore-scripts \
  physx-js-webidl@2.9.1 three@0.180.0 esbuild@0.25.12
python3 scripts/unity/capture.py
python3 scripts/unity/build.py
python3 scripts/unity/capture.py --game kapara --graphics
python3 scripts/unity/build.py --game kapara --pair
```

Open `.cache/unity/kapara/site/index.html` directly. The 3.26 MB file
includes PhysX, Three.js, four snapshots, the sliced code and license
notices. Omit `--graphics` and the first three setup commands for the
procedural view alone. Omit `--pair` to package Kapara alone. The first build writes
Don't Fall alone to `.cache/unity/site/index.html`. To use an existing
archive, pass its path to `capture.py`. All build products and traces
stay under `.cache/unity/`.

## Lift the native simulation

**Second hit** is a separate three-second Don't Fall challenge. Press Play
and coast to see the second collision push you off the island. Press **R**
and hold **W + D** to escape. **M** saves a standalone HTML file. Reopening
it replays at most 150 input masks from the checkpoint inside a fresh Wasm
instance, restoring the solver's internal state before you steer again.

On x86-64 Linux, use a recent Node.js and Chromium with Wasm tail calls.
The build needs permission to read its own stopped child via `/proc`.
It runs the pinned Linux release and takes several minutes on six cores.
The last command uses `agent-browser` to check playback and offline saves.

```sh
sudo apt-get install gcc libc6-dev curl mono-mcs libmono-cecil-private-cil wabt
npm install --prefix .cache/unity/deps --ignore-scripts three@0.180.0 esbuild@0.25.12
uv run --with unicorn==2.1.4 --with iced-x86==1.21.0 python -Bu scripts/unity/native.py
node scripts/unity/verify-browser.mjs "file://$PWD/.cache/unity/native/site/index.html"
```

Open `.cache/unity/native/site/index.html`. Keep the build private: it
contains translated parts of the Unity player, other libraries and live
process data. The game's MIT license doesn't cover the Unity engine.

1. [The probe](../scripts/unity/Native.cs) runs through a collision and
   collects the first power-up so Mono compiles both paths. It reloads the
   seeded scene, then keeps the time, script and 3D physics phases of
   Unity's `PlayerLoop`. Unity retains their order, coroutine queues and
   the condition that determines how many fixed steps to run.
2. [The checkpoint](../scripts/unity/checkpoint.c) intercepts the first
   time update of frame 186. It checks the recursive call site in the
   pinned player, recovers the dispatcher and root from the live process,
   restores the time callback and stops. Each lifted frame supplies two
   axes, advances a private clock by 20 ms and invokes the root once.
   Unity runs physics before the game's Update queues the next forces.
3. [The compiler](../scripts/native/sparse.py) runs that call in Unicorn,
   fetching pages on demand. It translates executed x86-64 blocks across
   Mono JIT memory, `UnityPlayer.so` and supporting libraries into one Wasm
   module. It retains the initial bytes read by those paths. The sole
   import, `host.miss`, reports missing addresses. No CIL interpreter,
   Unity API emulation or separate physics library runs in the browser.
4. [The builder](../scripts/unity/native.py) starts with nine constant
   inputs, a reversal that exercises a rare array copy and a pickup.
   It probes 3,000 routes ranging from short taps to long turns and sweeps
   21 reversal timings around the pickup to test grazing contacts.
   For each missing address it runs one failing input sequence against the
   original checkpoint, expands the slice and repeats the check.

For comparison, eight fresh desktop players run the default loop without
the warmup, phase filter or clock shim. The switch, pivot and brake routes
stay out of training. The checker compares 41 words per playable frame:
three bodies' positions, velocities and rotations, the steering direction,
Unity's frame counter, FixedUpdate, Update and LateUpdate counts, and the
power-up's presence, position and rotation about Y. It stops at the first
fall or the time limit. Only inputs go to the browser during verification.

Chromium matched all 1,172 playable frames in those eight runs. With
48 further randomized desktop runs and 20 nearby pickup approaches, the
total was **10,705 exact frames across 76 runs**. An offline save at frame
125 reproduced the remaining 25 frames, including the pickup on frame 147.
Another 1,000 steering sequences completed 138,007 frames in Node with no
missing addresses or nonfinite poses. That last check tested coverage only.

The playable cut runs at 50 Hz. In a separate timing experiment, cycling
Unity's capture interval through 10, 30, 20 and 40 ms produced 96 frames
with 120 physics steps. Wasm matched the desktop player on all 96 frames,
including 24 with zero fixed steps and 48 with two.

This is a single-threaded simulation slice of one Linux Unity version.
The menu hook, input axes, object observations, camera and end conditions
are game-specific. The procedural view excludes Unity's rendering and
audio. New JIT compilation, later waves and unobserved branches can still
stop the cut or read data the training runs missed.

## What crosses the engine boundary in the managed cuts

1. Each recipe names the menu method,
   gameplay components, callback roots, update order, seed and input routes.
   Mono.Cecil instruments a disposable copy of the player. In
   [Don't Fall](../scripts/unity/dont-fall.json) the probe samples after
   physics, follows references into prefabs, measures the arena with raycasts
   and records suspended coroutine locals. In [Kapara](../scripts/unity/kapara.json)
   it captures 198 generated obstacles and the runner just before movement.
   The score, camera and fall checks have already run for that tick. The
   browser runs them after physics, before the next movement callback.
2. [The slicer](../scripts/unity/Slice.cs) reads the **untouched** DLL. It
   follows managed calls and includes iterator constructors and `MoveNext`
   methods, including for routines already asleep at capture. For example,
   an active projectile needs its original launch position when it resets.
3. [The browser runtime](../scripts/unity/runtime.mjs) interprets those
   instructions, resumes timers and dispatches collision and trigger events
   from PhysX 5.12 WebAssembly. The game decides how to steer enemies, apply
   forces, award pickups and spawn waves. Web Audio synthesizes effects in
   response to game calls. No sound files or native traces ship in the page.

## Kapara's graphics come from the running player

To use the running game's **actual shaders and render passes**, replace the
two Kapara commands above with these. Add the 32-bit [OpenGL tracer
dependencies](slicing.md#trace-opengl-resources-at-draw-time) first.

```sh
python3 scripts/unity/capture.py --game kapara --gpu
python3 scripts/unity/build.py --game kapara --gpu
```

The tracer captures only the first camera render. The compiler matches
object matrices to scene entities, groups 416 draws into 12 templates and
keeps the original vertex streams, shader stages, textures and six render
targets. The [live renderer](../scripts/unity/gpu.mjs) rebuilds the visible
objects for the camera and each shadow cascade from the current PhysX
poses. It updates the view and shadow transforms before drawing. Later
camera images stay in the verifier, including the view near the finish.

This 3.63 MB standalone cut needs WebGL 2 with `EXT_color_buffer_float`
and multisampled HDR. On eight desktop reference views the worst mean
absolute RGB difference was 0.106/255. This adapter assumes Unity's
built-in forward renderer, one translating camera with fixed orientation,
one shared depth mesh and unambiguous object positions at capture. It
doesn't reconstruct Unity's UI. Add `--pair` to the build for the other
Unity game, or [pair Kapara with a native cut](slicing.md#play-with-reconstructed-graphics).

### Sampled materials instead of shaders

The earlier `--graphics` mode uses a smaller approximation.
[The graphics probe](../scripts/unity/Visuals.cs) reads the camera, fog,
directional light, one shared 24-vertex mesh and three material assignments.
It renders each material on a test plane with six face normals, with and
without sunlight. A floating-point target keeps bright highlights intact
until fog blends them with the background. The cut stores those directional
color samples, not the Unity shader code or a recording of the course.

[WebGL](../scripts/unity/graphics.mjs) places the mesh at each live pose,
samples the material by view direction and face, then applies dynamic
shadows and fog. A single near shadow map approximates Unity's shadows.
This path assumes axis-aligned, untextured Standard surfaces in gamma space
under one directional light. It excludes particles and the original UI.
Don't Fall still uses procedural art in place of its third-party assets.

With ImageMagick 7 (`magick`) installed, the browser check compares the
640 × 400 canvas against eight native camera renders from two routes.
The largest mean absolute RGB error was 0.388 out of 255 per channel, or
0.776 over the lower half alone, including checks from Slalom and a saved
cut. Shadow edges still differ. The native images stay in the build cache.

## Compare managed behavior separately from physics

The browser checks need `agent-browser` and Chromium with WebGL 2. Pass
the URL of a served build to check that page instead of the local file.

```sh
node scripts/unity/check.mjs
node scripts/unity/verify-browser.mjs
node scripts/unity/verify-browser.mjs "file://$PWD/.cache/unity/kapara/site/index.html"
```

**Kapara:** Five routes cover 2,665 ticks. The browser also repeats 911 ticks
from Slalom. With only steering inputs, the four losses and the win occurred
on the same ticks as in Unity. Peak player position, camera position and
score errors were each below 0.000092. A downloaded mid-slalom save also
reproduced the loss at tick 702 and the win at tick 1,329 offline. The
paired check switches away and back and compares both paused states.

Kapara's older solver applied the friction limit at both anchors on a
flat box contact. The recipe doubles friction for that case in PhysX 5.
This approximation is specific to the tested contacts. The cut ends when
the game calls its level-complete or game-over method.

**Don't Fall:** Four native routes cover 1,130 ticks. Both checks also start from the
second snapshot and repeat the last 195 ticks of the pickup route.

- With native poses and contact events supplied to the scripts, all 3,411
  force calls matched in kind and order. The largest vector error was below
  0.000011. The check also compares random state and pickup positions.
- With **only inputs** supplied to the browser, all six observed impacts
  were within one tick of Unity. From Power play the pickup, powered hit
  and second wave matched at ticks 321, 373 and 457. From First clash the
  same route picked up the diamond three ticks late and hit one tick late.
  Peak position errors were 0.257 world units for the player, 2.206 for
  enemies and 2.095 for the projectile. One small ball is 1.5 units across.
- The browser check also moves with a held key, saves during wave two,
  disables networking, reopens the downloaded file and compares repeated
  and different inputs. Saves preserve contacts and pending impulses, but
  do not serialize the solver's internal caches.

Both games use the same Mono adapter with game-specific recipes and views.
The interpreter handles the observed CIL subset and the host
implements selected Unity APIs and collider types. It cannot load arbitrary
Unity games, IL2CPP binaries or animation systems.

Kapara is © 2018 Giora Guttsait and Don't Fall is © 2024 Mohammad Ghaderi
(both MIT). See the [bundled notices](../scripts/unity/licenses.txt) for
both games, Three.js, physx-js-webidl and NVIDIA PhysX.
