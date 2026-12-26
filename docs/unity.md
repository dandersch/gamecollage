# Play a slice of a compiled Unity game

The [Don't Fall v1.1 Linux release](https://github.com/MohammadGhaderi0/Don-t-fall/releases/tag/v1.1)
uses Unity 2022.3.5f1 and Mono. The browser runs 33 methods (1,047 CIL
instructions) from the game's original managed assembly. It runs neither
the Unity player nor a recording. This is a standalone experiment with
two starting points in one game, separate from the F1 collage player.

Choose **First clash** for the opening duel or **Power play** to start
6.1 seconds later on a branch approaching a pickup. You're the blue ball.
In Power play, press **Play** and let the ball coast into the gold diamond.
Try again holding **S** to see how the encounter changes.

- Roll with **W/S** or **↑/↓**. Turn the camera and steering direction with
  **A/D** or **←/→**. You can also hold the on-screen controls.
- Press **Space** to pause or resume and **R** to reset the selected moment.
- Press **M** or choose **Save moment**. Open the downloaded HTML in a
  WebGL 2 browser. **Saved** starts at your cut, and both original starts
  remain available. Saving again replaces the saved slot in the new file.

## Reproduce the cut

Run from the repository root on x86-64 Linux with Python 3.10+, Node.js
22+, npm and Mono. The following Debian setup uses the pinned, SHA-256
checked release. Capture executes the game headlessly in temporary
directories; only run a player you trust.

```sh
sudo apt-get install curl mono-mcs libmono-cecil-private-cil libmono-system-json4.0-cil
npm install --prefix .cache/unity/deps --ignore-scripts \
  physx-js-webidl@2.9.1 three@0.180.0 esbuild@0.25.12
python3 scripts/unity/capture.py
python3 scripts/unity/build.py
```

Open `.cache/unity/site/index.html` directly. The file is about 2.77 MB
including PhysX, Three.js, both snapshots, the sliced code and license
notices. To use an existing archive, pass its path to `capture.py`.
All game files, traces and build products stay under `.cache/unity/`.

## What crosses the engine boundary

1. [The recipe](../scripts/unity/dont-fall.json) names the menu method,
   gameplay components, callback roots, update order, seed and input routes.
   Mono.Cecil instruments a disposable copy of the player. The probe feeds
   fixed inputs at 50 Hz and samples before the first gameplay update of a
   frame, after physics. It follows object references into prefabs, measures
   the supporting surface with raycasts and records script fields, rigid
   bodies, input axes, random state and suspended coroutine locals.
2. [The slicer](../scripts/unity/Slice.cs) reads the **untouched** DLL. It
   follows managed calls and includes iterator constructors and `MoveNext`
   methods, including for routines already asleep at capture. For example,
   an active projectile needs its original launch position when it resets.
3. [The browser runtime](../scripts/unity/runtime.mjs) interprets those
   instructions, resumes timers and dispatches collision and trigger events
   from PhysX 5.12 WebAssembly. The game decides how to steer enemies, apply
   forces, award pickups and spawn waves. Three.js draws original procedural
   geometry with a wider camera. Web Audio synthesizes effects in response
   to game calls. No original art, sound files or native traces ship in the page.

## Compare managed behavior separately from physics

The second check needs `agent-browser` and Chromium with WebGL 2. Give it
the URL of a served build to check that page instead of the local file.

```sh
node scripts/unity/check.mjs
node scripts/unity/verify-browser.mjs
```

The four native routes cover 1,130 ticks. Both checks also start from the
second snapshot and repeat the last 195 ticks of the pickup route.

- With native poses and contact events supplied to the scripts, all 3,411
  force calls matched in kind and order. The largest vector error was below
  0.000011. The check also compares random state and pickup positions.
- With **only inputs** supplied to the browser, all six observed impacts
  were within one tick of Unity. From Power play the pickup, powered hit
  and second wave matched at ticks 321, 373 and 457. From First clash the
  same route picked up the diamond three ticks late and hit one tick late.
  Peak position errors were 0.255 world units for the player, 2.205 for
  enemies and 2.095 for the projectile. One small ball is 1.5 units across.
- The browser check also moves with a held key, saves during wave two,
  disables networking, reopens the downloaded file and compares repeated
  and different inputs. Saves preserve contacts and pending impulses, but
  do not serialize the solver's internal caches.

This is a game-specific Mono adapter. The interpreter handles the observed
CIL subset, the probe assumes one physics step per update and the host
implements selected Unity APIs and collider types. It cannot load arbitrary
Unity games, IL2CPP binaries, original shaders or animation systems.

Don't Fall is © 2024 Mohammad Ghaderi (MIT). See the [bundled notices](../scripts/unity/licenses.txt)
for the game, Three.js, physx-js-webidl and NVIDIA PhysX.
