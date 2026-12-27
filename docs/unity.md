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

**Second hit** is a separate seven-second Don't Fall challenge. Press Play
and coast to see the second collision push you off the island. Press **R**
and hold **W + D** to escape. Or select **Wave 2** and hold **W** to pick
up the growth potion. **M** saves a standalone HTML file. Reopening it
restores the solver, both stacks and the parked worker's registers directly
at the saved frame. You can steer immediately, with no input replay.

On x86-64 Linux, use a recent Node.js and Chromium with Wasm tail calls.
The build needs permission to inspect its own stopped child via `/proc`
and `ptrace`, plus a working OpenGL driver (Mesa software rendering works).
It runs the pinned Linux release and takes several minutes on six cores.
The last command uses `agent-browser` to check playback and offline saves.

```sh
sudo apt-get install gcc libc6-dev curl mono-mcs libmono-cecil-private-cil wabt xvfb xauth libgl1 libgl1-mesa-dri
npm install --prefix .cache/unity/deps --ignore-scripts three@0.180.0 esbuild@0.25.12
uv run --with unicorn==2.1.4 --with iced-x86==1.21.0 python -Bu scripts/unity/native.py
node scripts/unity/verify-browser.mjs "file://$PWD/.cache/unity/native/site/index.html"
```

Open `.cache/unity/native/site/index.html`. Keep the build private: it
contains translated parts of the Unity player, other libraries and live
process data. The game's MIT license doesn't cover the Unity engine.

1. [The instrumenter](../scripts/unity/Instrument.cs) finds literal
   `GetAxis("Horizontal")` and `GetAxis("Vertical")` reads in MonoBehaviour
   methods. [The probe](../scripts/unity/Native.cs) follows the reader's
   collider, raycasts down to find the platform, observes `Camera.main` and
   tracks bodies and triggers, including new `Instantiate<GameObject>` results.
   Two warmup runs exercise a powered collision, wave transition and growth
   potion so Mono compiles those paths. After reloading the seeded scene,
   the probe retains the time, script and 3D physics phases of `PlayerLoop`.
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
4. [The builder](../scripts/unity/native.py) also captures a parked
   `Job.worker 0`. At a matching private futex wake, execution switches to
   the worker's stack, registers and thread-local storage. The next wait
   returns control to the main thread. Both use the same Wasm memory on
   one CPU. This handles one worker and one wait site, not a parallel pool.
5. Training starts with nine constant inputs and selected routes through
   a reversal, both pickups and wave two.
   It probes 3,000 routes ranging from short taps to long turns, 21 grazing
   approaches to the first pickup and 228 ways of entering wave two. The
   last group varies when to release the turn and whether to roll forward,
   backward or coast from the second checkpoint.
   The builder traces failing routes from the original checkpoint, starting
   with one per missing address. If several failures share an address it
   uses spare workers to trace more than one. It repeats the full check
   after repairing the failures. These probes test coverage, not accuracy.

**Unity light** uses a [separate graphical player](../scripts/unity/Lighting.cs)
to measure each material's average color over 32 × 17 normal directions,
the sky, the deck and the light direction. [WebGL](../scripts/unity/lighting.mjs)
applies those measurements to collision proxies with live shadows and the
captured orthographic camera. The marker and stripes are new. Neither view
includes the original meshes, textures, skybox, UI or audio.

Eleven fresh desktop players run the default loop without warmup, phase
filter or clock shim. The switch, pivot and brake routes stay out of training.
The checker compares 203 words per frame: eight collider slots (position,
velocity, rotation, radius and trigger scale), 32 audio cues, camera pose
and four frame and callback counters. Only input masks go to the browser during verification.
Chromium matched **2,449 frames** with 5,961 completed worker handoffs.
On the wave route the first rival disappeared on step 232 and two spawned
on step 233. Holding W from step 240 enlarged the player on step 311.

An extended comparison added 48 randomized desktop runs and 22 distinct
turn or roll variations. Across all 81 runs Chromium matched **18,134
frames** with 45,047 worker handoffs. An offline save on tick 269 matched
the final 81 frames when coasting and branched when steered. Some of the
turn variations also appear in the coverage probes.

The playable cut runs at 50 Hz. In a separate timing experiment, cycling
Unity's capture interval through 10, 30, 20 and 40 ms produced 96 frames
with 120 physics steps. Wasm matched the desktop player on all 96 frames,
including 24 with zero fixed steps and 48 with two.

Don't Fall uses the legacy input API and eight collider slots. This cut
ends at a fall or 350 ticks. New JIT compilation and unobserved branches
can still stop the cut or read data the training runs missed.

## Land RocketSlam

[RocketSlam v1.0.0](https://github.com/hhvitek/hhvitek-rocket-slam/releases/tag/v1.0.0)
starts here on level 1, descending at 17.3 m/s with about 50 metres to go.
Hold **Space** or the thrust button to brake. **P** pauses, **R** resets.
Try **Play** without thrust first. After the crash, choose **Last chance**
to rewind to frame 66 and hold **Space**. Compare with frame 67 by
dragging the timeline on a fresh coast.
That 20 ms delay changes a 1.66 m/s landing into a 3.19 m/s hard impact.
The game allows 2.5 m/s and checks stability for another three seconds.

Use the [native setup](#lift-the-native-simulation) above, then run:

```sh
xvfb-run -a uv run --with unicorn==2.1.4 --with iced-x86==1.21.0 python -Bu scripts/unity/native.py --game rocket
node scripts/unity/verify-browser.mjs "file://$PWD/.cache/unity/rocket/site/index.html"
python3 scripts/native/survey.py .cache/unity/rocket
```

Open `.cache/unity/rocket/site/index.html` or [pair the build](scenes.md#build-and-recut)
using `--cut .cache/unity/rocket coast 66`. The [recipe](../scripts/unity/rocket.json)
pins the Linux Unity 6000.6.9f1 Mono release. It uses a named assembly and
an Input System action instead of the older keyboard or axis readers.
The [probe](../scripts/unity/Rocket.cs) supplies the held thrust button and
reads the pose, fuel, thrust, guidance and landing evaluator. Unity runs
the upper descent before capture. The translated frame loop, job worker,
PhysX and assisted flight logic run in the browser for up to 825 ticks.

The cut uses the [captured scene](#capture-unity-6-graphics) by default.
Choose **Remix** for the [offshore range](../scripts/unity/rocket.mjs).
Audio, menus, score tracking and other levels stay outside this cut.
The builder warms both landing outcomes, checks delayed and interrupted
burns, and resumes the same stopped player on the CPU to verify one run.
Fresh Unity processes can settle slightly differently after contact even
with the same input. To keep a particular touchdown, build directly from
the [live recorder](scenes.md#record-your-own-clips) with `--compile`,
or rewind and save from an offline file. Reloading a saved input sequence
starts a new process and may fail the replay check.

## Capture Unity 6 graphics

RocketSlam and Bowling 3D share a [scene probe](../scripts/unity/World.cs)
and a [WebGL renderer](../scripts/unity/world.mjs). Both builds run the
probe automatically. To add graphics to existing full cuts without tracing
the CPU again, run these commands after the native setup above. Use current
Wasm builds with worker register exports for rewind and saves.

```sh
for game in rocket bowling; do
  xvfb-run -a uv run --with unicorn==2.1.4 --with iced-x86==1.21.0 python -Bu scripts/unity/native.py --game "$game" --graphics-only
done
python3 scripts/scene.py --cut .cache/unity/rocket burn 0 --cut .cache/unity/bowling straight 0 -o .cache/scenes/unity.html
node scripts/unity/verify-browser.mjs "file://$PWD/.cache/scenes/unity.html"
```

The CPU cut runs without graphics. A second player reaches the same point
with presentation enabled. It reads the vertex and index buffers even when
the imported model has no readable CPU copy, keeps the submesh material
ranges and reads textures through a render target. The probe also captures
the sky in six directions and bakes terrain layers onto nested height grids.
The separate `camera.png` stays on the build machine. The browser check
uses ImageMagick (`magick`) to compare the opening render against it.

The builder matches rigid bodies by their positions **before** any trim.
It rejects duplicate matches and distances over 25 cm. Child meshes keep
their transform relative to the body, so all 13 booster parts follow one
live pose. Bowling supplies the camera pose each tick. RocketSlam's CPU cut
omits the camera script, so the renderer interpolates camera offsets and
indicators along the nearest segment of a sampled descent. A slower burn
changes when the camera moves. Rewind, **Remix** and **Original** leave
the same scene bindings in place.

This covers rigid meshes, not skinned animation, particles, spawns or
arbitrary shaders. WebGL approximates URP Lit and Unlit, lights and
shadows. Distant repeated meshes can use fewer triangles. The recipes
still select the game, input hooks and checkpoint. Keep the generated
files private: they contain scene assets as well as translated code.

### Replay Bowling's original shaders

With `libgl-dev` and `libegl-dev` installed, add `--gpu` to the Bowling
build below to capture the player's OpenGL commands instead of querying
Unity for geometry and materials. To reuse an existing CPU cut:

```sh
xvfb-run -a uv run --with unicorn==2.1.4 --with iced-x86==1.21.0 python -Bu scripts/unity/native.py \
  --game bowling --gpu --graphics-only
node scripts/unity/verify-browser.mjs "file://$PWD/.cache/unity/bowling/site/index.html"
```

The [binder](../scripts/slices/bindings.py) finds adjacent model and inverse
matrices in uniform buffers and matches their translations to the ball and
ten pins within 5 mm. Only the first pair in a bound range counts: later
records can belong to unrelated draws. The [player](../scripts/unity/gpu.mjs)
updates all 44 bindings from live Wasm poses and rotates and translates the
view while keeping each pass's projection. No shader names or mesh IDs are
required. For `--window`, matching uses the release poses before preroll.

One opening submission supplies 878 draws. Simplifying repeated meshes
reduces the triangle count across passes from 5.91 million to 278,171.
The browser check compares against two desktop images kept outside the
player. Mean absolute RGB error was 0.78/255 at release and 4.06/255 at
tick 70, a view the binder never saw. It also checks that steering changes
the image at the same tick.

This assumes one rigid object per draw, unique origins and a fixed lens.
Visibility and light clusters stay at their opening settings, so the purple
light near the pins fades as the camera moves. `--gpu` still samples the
rigid bodies and camera through Unity. To remove those reads, rebuild the
simulation with `--memory-poses` instead.

### Drive Bowling from Wasm memory

```sh
xvfb-run -a uv run --with unicorn==2.1.4 --with iced-x86==1.21.0 python -Bu scripts/unity/native.py \
  --game bowling --memory-poses --out .cache/bowling-memory
node scripts/unity/verify-browser.mjs "file://$PWD/.cache/bowling-memory/site/index.html" \
  .cache/bowling-memory/references.json
```

The CPU cut skips collider discovery and never asks Unity for a body or
camera pose. A separate graphics run captures the opening draw list and
six more sets of uniforms. The [matcher](../scripts/unity/rigid.mjs)
compares model axes and translations with positions and XYZW quaternions
in the stripped guest. Every byte must be present. The controlled body must
follow the GPU trajectory, as must the camera. Other bodies can settle
slightly differently and take different paths after impact.

Steering exposes two pins a straight throw missed. All bodies must share
a record layout. When several copies agree at release, a majority must
agree through all calibration throws. The player reads 84 floats per tick:
seven for each of eleven bodies and seven for the camera. It ships only
the opening GPU frame and the word indices, without the calibration runs.

In a separate build with Unity's getters enabled for comparison, all
38,760 poses across 19 throws agreed within 0.000001 world units in
position and 0.00000014 in quaternion distance. In a stripped build,
all 14,280 pose words in a 170-tick countersteer matched the resumed
desktop process bit for bit. The ordinary exchange check in this mode
covers audio cues and frame counters, not poses.

`--game bowling` uses the Bowling recipe and pin-count rule. Both the
scored and discovered cuts assume stable memory locations for a whole throw.
Use the offline timeline to trim after capture. `--window` may miss the
motion needed for calibration. Live repairs preserve the bindings, but the
alternate **Remix** view needs collider dimensions the cut no longer reads. `--graphics-only`
can refresh a scored Bowling build made with the same mode.

### Discover a Unity cut without a recipe

For a trusted Linux x86-64 Mono installation, use `--discover` instead of
`--game`. It runs the player as your user, **not in a sandbox**. The digest
pins a copy of the installation, not a zip or a single executable. Verify
the release independently before trusting it. For example, with the
original Bowling 3D v1.0.0 Linux directory:

```sh
xvfb-run -a uv run --with unicorn==2.1.4 --with iced-x86==1.21.0 python -Bu scripts/unity/native.py \
  --source /games/Bowling3D --out .cache/discovered \
  --discover 5215d0d2cd7256be1b1b0b3605bfd7fde5fb848b997f75ff72171d4923526286
node scripts/unity/verify-browser.mjs "file://$PWD/.cache/discovered/site/index.html" \
  .cache/discovered/references.json
```

For a different trusted installation, compute its digest as follows.
Keep the output outside the installation and private. This uses the same
native and GL dependencies as the memory build above.

```sh
PYTHONPATH=scripts/unity python3 -c 'from pathlib import Path; from capture import installation; print(installation(Path("/games/example")))'
```

Add `--scout-only` to test controls in the desktop player without building
Wasm or capturing graphics. `discovery.json` in the output directory records
the assembly, reader, input pattern, startup level, polling interval and
motion responses. The level is the build index the scout requested; a menu
can still load another scene. The installed files stay untouched.

The [instrumenter](../scripts/unity/Instrument.cs) scans non-framework DLLs
listed in `ScriptingAssemblies.json`. It requires one movement reader across
the assemblies. It recognizes held keyboard pairs, literal `Horizontal` and
`Vertical` axes, `InputAction.ReadValue<Vector2>()` with an optional unique
held button, and simple `InputValue.Get<Vector2>()` callbacks that store two
fields read in `FixedUpdate`. In the last case it calls the setter before
each physics step. These are logical inputs, not a reconstruction of the
player's hardware bindings. IL2CPP and arbitrary action maps aren't supported.

The scout tries numbered scenes until it observes polling. It seeds Unity's
random generator at scene load, runs neutral twice and then holds each input
in a fresh process. The same bodies must start within 0.001 world units and
neutral positions must repeat within that tolerance during polling. At least
one input must move a body more than 0.01 units from its reference at the
same tick. When steering alone does little, it compares a powered turn to
straight acceleration. Body indices apply only to these trials.

With all game recipes excluded from the builder, these Linux Mono
players all reached gameplay. Distances are peak differences in world units
over the sampled interval, not scores or distances travelled.

| Player | Reader | Startup level | Example response |
| --- | --- | ---: | ---: |
| Don't Fall | axes in `Update` | 1 | forward + left vs forward: 33.17 |
| [Unity Lab](https://github.com/miguelrg14/Unity-Lab/releases/tag/v1.0.4) | axes in `UnityLab.Racing.dll` | 1 | forward + right vs forward: 7.83 |
| [Unity Minigames](https://github.com/PresidenteOG/unity-minigames/releases/tag/v1.0.0) | axes in `FixedUpdate` | 3 | right: 5.47 |
| [Roll-a-Ball](https://github.com/RoseDellenbach/Roll-a-ball/releases/tag/V1.0) | input callback | 0 | left: 21.87 |
| RocketSlam | action in `RocketSlam.dll` | 1 | held button: 163.34 |

#### Play the five movement cuts

Omit `--scout-only` to compile the 50 Hz frame loop and its worker to
Wasm. Build each installation as above, with its own digest and output
directory. Combine the resulting directories in the order you want to play:

```sh
python3 scripts/scene.py --cut .cache/roll neutral 0 --cut .cache/minis neutral 0 \
  --cut .cache/lab neutral 0 --cut .cache/fall neutral 0 --cut .cache/slam neutral 0 \
  -o .cache/five.html
node scripts/unity/verify-browser.mjs "file://$PWD/.cache/five.html" \
  .cache/{roll,minis,lab,fall,slam}/references.json
```

Press **WASD** or the arrow keys to move. **Space** holds
the optional action (thrust in RocketSlam). **P** pauses, **R** restarts
and **F1** cycles through the cuts. **Watch run** plays a captured input
sequence until you take control. Rewind to any played frame to branch.
**Save moment** exports one game or the current game and its successor.

The physics view draws collider shapes at the checkpoint and follows live
rigid-body poses and activation. Boxes and spheres retain their shape;
other colliders use their bounds. The camera follows the body whose motion
differs most from neutral under held or mixed inputs. A collision can move
another body farther than the player, so this is a heuristic. The view
doesn't reproduce the original art, UI, later spawns or changes to static
geometry. The game's code still handles contacts, pickups and movement.

By default capture starts ten ticks into polling and runs for up to 100
ticks (two seconds). A request to destroy the input reader or
load a numbered scene ends the cut before the transition. For example,
holding forward in Roll-a-Ball ends at tick 54. At most 76 rigid bodies
fit in the current exchange page.

The builder warms the real player with the movement controls, then tests
120 additional input sequences in strict Wasm. It retraces misses. If a
traced move still fails, Mono may have compiled a new callback after the
checkpoint. The builder detects changes to executed code and warms those
moves on desktop before retracing, with at most four restarts.
It checks the new module against x86 traces, including up to eight held-out
routes, and compares a mixed-input route with the resumed desktop player.
New inputs can still reach uncovered paths. The browser verifier compares
the raw observation words before trying the controls and offline saves.

#### Cut a later movement interval

Pass `--window forward 390 645` to `native.py --discover ...` to hold
forward on the desktop for 390 ticks, then lift just the next 255 ticks.
Or replace `forward` with a [recording](scenes.md#record-your-own-clips).
These are half-open intervals measured from the first controllable tick
of the default cut. The recording limit is 5,400 ticks (108 seconds),
not a guarantee that a game can be lifted for that long. The keyboard
launch path below still needs a complete throw.

Unity plays the lead-in before stopping its threads. A separate graphics
run replays the same inputs before capturing the camera and visible scene.
The private `stage.json` keeps the lead-in for `--graphics-only`. The
offline file starts at the selected checkpoint with no earlier inputs.
The selection must match the recording's observation digest when supplied,
including audio cues, body poses, camera and phase counts.

The tracer shares x86 checkpoints along the demonstrated route and probes
alternate moves on private copies of memory. It compares the probes with
the stripped Wasm module, then checks that the marked inputs agree with
the resumed player. `--quick` reduces coverage, not these comparisons.
Games can still diverge across launches, especially during contact.

Discovery runs with an empty profile. For simple saves under Unity's
`persistentDataPath`, the instrumenter redirects `File.Exists`, text
reads and writes, moves and replacements into guest memory. Warmups reset
that state and PlayerPrefs. This doesn't implement arbitrary file access,
streaming, cloud saves or level changes. Only run trusted installations.

#### Choose graphics for movement cuts

By default the builder only packages the physics view. Add `--gpu` or
`--measure` to the `--discover` command before combining the cuts. Both
use the running game's main camera and rigid bodies. Select **Physics**
in the player to compare the same instant, then switch back without
restarting. To refresh graphics on a cut built with a live camera, repeat
the build with `--graphics-only` and the desired graphics flag.

| Option | Browser view | Tested releases |
| --- | --- | --- |
| `--gpu` | **Shaders** replays the intercepted OpenGL draws in WebGL 2 | Unity Minigames, Unity Lab |
| `--gpu` | **Meshes** uses GPU buffers and reconstructed materials when terrain or incomplete bindings prevent draw replay | RocketSlam |
| `--measure` | **Primitives** uses bounds, simple shapes and average colors, without packaging source meshes or textures | Roll-a-Ball, Don't Fall |

Use `--gpu` only with permission to capture the artwork. A separate desktop
run records an opening draw list and each renderer's transform relative to
its parent body. For a later cut, the builder matches bodies by their
positions at the start of the scene, before collisions can push them apart
across launches. The graphics run tracks those same objects to the cut.
If the cast changes, the builder falls back to matching at the cut itself.
It then matches each part's world matrix to the active instances in the draw list.
Unity Lab's four cars use 20 parts across 80 uniform block locations. If
only some parts match, the builder uses the mesh view for the whole scene.
Ambiguous body positions stop the build.

The verifier compares the opening and a later frame (neutral by default,
the selected inputs for an interval) with desktop
pixels for `--gpu`. At tick 70 the mean absolute RGB errors on a 0–255
scale were 0.63 for Unity Minigames, 1.30 for Unity Lab and 9.86 for
RocketSlam. `--measure` skips desktop screenshots. All five checks also
require different inputs to change the rendered image at the same tick.

The draw list can miss geometry revealed by a turn. Child parts move with
their parent, so independent wheel animation and particles aren't captured.
The mesh view approximates lighting and terrain. For a single moving body,
it interpolates detached markers along the sampled path by position; they
can drift when you steer away from that path.

#### Discover a keyboard steering pair

For two letter keys read via `Keyboard.current` and `isPressed` in `FixedUpdate`,
the builder uses the GPU and memory binding path described above. First
it follows direct calls from a `UnityAction` to `LoadScene` if present and
pulses an optional `Update` key one second in. Capture starts ten ticks into
the polling interval and includes a second of follow-through after it ends.

The builder compares two holds against neutral motion along the opening
camera's right axis. The first body to respond in opposite directions
determines the left and right buttons, even when the code reads the right
key first. Tied responses, ambiguous menus and inconsistent rigid layouts
stop the build. The offline player keeps the original letters and arrow
keys, shows time remaining instead of inferring a score, and synthesizes
audio from intercepted one-shot cues.

This steering path needs a 50 Hz player loop, at least 105 consecutive ticks
of control polling, a moving perspective camera and rigid GPU draws as above.
On Bowling it found A/D, Space and checkpoint 163. A test copy with
renamed menu methods, J/L/F
and different launch timing yielded checkpoint 150. Reversing the forces
and assigning R/M also reversed the on-screen buttons. These are variants
of one game. With game recipes excluded from the builder, all 12,936 pose
words from a 154-tick countersteer matched the resumed desktop process bit
for bit in offline Chromium.

## Pair two native Unity versions

[Bowling 3D v1.0.0](https://github.com/for5en/unity-bowling-3d/releases/tag/v1.0.0)
uses Unity 6000.2.7f2 on Linux x86-64. To pair it with the Unity 2022
cut above, build Don't Fall first, then run:

```sh
xvfb-run -a uv run --with unicorn==2.1.4 --with iced-x86==1.21.0 python -Bu scripts/unity/native.py --game bowling --pair
node scripts/unity/verify-browser.mjs "file://$PWD/.cache/unity/bowling/site/index.html"
```

Open `.cache/unity/bowling/site/index.html`. Omit `--pair` to build
Bowling alone. Unity 6 needs an X display for input even with `-nographics`.
Keep these builds private for the same reasons as the Don't Fall cut.

Press **Play** to roll straight. Tap, hold or reverse **A/D** or **←/→**
at any point in the 3.4-second throw. Unity samples steering every 20 ms.
A tap that starts and ends between steps lasts one tick. Try a light touch:
holding a direction from release can send the ball into the gutter.
**F1** switches games, preserving both Wasm instances. **M** saves the
active module and a compressed memory delta from its initial state. Even
when you save again, the new file needs only that module and one delta.

The dispatcher discovery, worker scheduling and x86 compiler are shared.
The probe also recognizes `Keyboard.current` reads of A, D and Space via
the new Input System. It groups compound colliders by rigid body, giving
the ball and ten pins eleven slots in the observation buffer. The
[recipe](../scripts/unity/bowling.json) selects the menu, release timing,
warmups and checkpoint. The game applies torque in `FixedUpdate` and its
own physics resolves the contacts. The [captured alley](#capture-unity-6-graphics)
and [remix](../scripts/unity/bowling.mjs) share the live camera and body
poses. The HUD estimates fallen pins using the game's height test.
The mixer, score screen and next throw are outside the cut.

Both native cuts intercept `AudioSource.PlayOneShot`. The lifted code
chooses the clip, pitch and gain, including overlapping impacts on the same
tick. Each frame has room for 32 triples; overflow fails the capture. The
browser uses the [same Web Audio voices](../scripts/native/openal.mjs) as
the OpenAL cuts, with synthesized effects in place of the recordings.
Restoring a save and retracing a missed step both suppress past sounds.
The browser check compares nonempty voice starts with the x86 pitch and
gain words during play and after restoring a save.

**Coverage expands at build time.** The builder starts with 21 x86 traces
and probes the resulting Wasm with 4,625 distinct throws. These include
all 243 throws from the old five-beat controls, one- to four-tick taps at
every start time, holds, reversals and spaced corrections. Each probe runs
all 170 ticks, even after the ball drops below the lane.

The builder groups failures by missing address and traces representative
inputs from the same stopped process. It merges the newly reached blocks
and initial bytes, recompiles, retries every failure, then checks the full
set again. A build that cannot cover the probes fails. The HTML contains
no reference trajectories and needs no training server. A new combination
can still reach an uncaptured path. The [interactive player](scenes.md#continue-past-a-missing-path)
tries the original input in estimated play. If that fails, it rolls back
and tries a short input adjustment or rewinds for another turn. The
verifier still stops on the first missing address.

Completion alone doesn't establish accuracy. The checker compares 239
words per tick against x86, including 24 probe routes that contributed no
code or data to the build. It also resumes the stopped Linux player on the
CPU for a right turn followed by a left correction. Fresh launches can
settle the pins differently, so the comparison uses the same starting
memory and filtered loop. These checks cover two Mono releases, not
arbitrary Unity builds or IL2CPP.

In a Unity 6 capture, 2,893 probes failed initially. Seven rounds of
repair added 156 x86 traces and reduced that to zero. A separate test of
1,200 unseen throws with staggered taps and holds still hit three missing
paths. Chromium matched **38,250 frames** across 225 throws: the 21 seeds,
156 repairs, 24 unmerged probes and 24 additional x86 recordings outside
the probe set. The CPU continuation matched all 170 frames. With networking
off, a save at tick 31 matched all three continuations through tick 170.

## Repair missing paths while playing

Use `--serve PORT` to keep a private copy of the stopped player available
to the compiler. `--on-demand` skips the broad coverage sweep so you can
start playing after the seed routes. Omit it for fewer interruptions.

```sh
xvfb-run -a uv run --with unicorn==2.1.4 --with iced-x86==1.21.0 python -Bu scripts/unity/native.py --game bowling --serve 8080 --on-demand
```

Open `http://127.0.0.1:8080/` when the trainer starts listening. For an
end-to-end test, run `node scripts/native/verify-repair.mjs http://127.0.0.1:8080/`
in another terminal. It finds a single tap that actually traps, drives the
browser through that tick, saves and checks the remaining frames offline.
Omit `--game bowling` to train Don't Fall. With `--pair` only the selected
game has a live checkpoint. Use one trainer per game, on a trusted machine.

For a discovered movement game, add `--serve 8080 --on-demand` to the
`--discover` command, including `--window` and `--gpu` or `--measure` if
desired. Pass the build directory as the second argument to
`verify-repair.mjs`. It searches for an uncovered combination of movement
and action inputs, then checks the repaired frames in an offline download.

The trainer also supports `--memory-poses` on a complete Bowling throw and
the equivalent automatic mode on discovered steering games. A repair may
insert pages before the ball, the camera or just one pin. The player
resolves the calibrated locations through each new module's page table
when it opens a guest. The verifier compares the whole demo, including
the bound poses, before and after a repair.

On a missing address the browser freezes the simulation and sends **only
the button history through the failed tick** to the same origin. The
[trainer](../scripts/native/trainer.py) checks the checkpoint token, input
alphabet and length, then reproduces the trap in the released Wasm. It
discards the failed step and replays the good prefix privately with the
original backing pages. Both threads' registers, stacks and changed pages
transfer to the x86 tracer at the last good frame. Only the missing step
and up to 90 neutral ticks need x86 tracing. The trainer checks the new
Wasm against the prefix, the new x86 observations and every earlier
reference before publishing. The page
rebuilds both stacks from the start, including the interrupted tick, and
continues without advancing the clock for the wait. Pausing or switching
games during repair leaves the repaired cut paused.

Repairs take seconds, not milliseconds. This only handles coverage traps,
not undetected state drift, unsupported instructions or missing JIT code.
A failed check leaves the previous build in place. The updated HTML under
`.cache/unity/{bowling,native}-live/site/` and downloaded saves contain the
new code but no checkpoint token. They play offline and cannot request
more repairs. Stop the trainer with Ctrl+C to release the native process.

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

The [binder](../scripts/slices/bindings.py) compares GL submissions at
ticks 0 and 560 with the managed simulation snapshots. It finds the eye,
projection and model/inverse pairs by their values. It groups objects by
geometry and material inputs that vary within a shader in a single frame.
It needs no renderer IDs, material queries or known shader names. It matched
200 objects at the start and checked the 192 still submitted at tick 560.

Only the opening submission ships: 416 draws become 10 templates. The
[live renderer](../scripts/unity/gpu.mjs) moves the world relative to the
opening camera and culls the current poses for each shadow cascade and the
main view. On eight desktop reference views the worst mean absolute RGB
difference was 0.104/255. The 3.68 MB cut needs WebGL 2 with
`EXT_color_buffer_float` and multisampled HDR.

This path assumes one translating camera with fixed orientation and lens,
unique entity positions, centered unit meshes shared between color and depth,
and fixed materials with all objects visible at the cut. It still needs the
managed simulation recipe and doesn't reconstruct Unity's UI.
Add `--pair` to the build for the other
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
