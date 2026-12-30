# Start playing at a frame you choose

Record your own run with `scripts/studio.py` or select an existing route
with `scripts/scene.py`. Both produce a private offline HTML file. Only
[connected play](#continue-past-a-missing-path) can hand control back to
the desktop after capture. In the download, WebAssembly
runs the game and its worker, WebGL 2 draws it and Web Audio plays sounds.

| Input | Example route and frame | What is happening |
| --- | --- | --- |
| [Squash the Creeps PCK](https://godotengine.github.io/godot-demo-projects/3d/squash_the_creeps/index.pck), Godot 4.7.1 | `score 104` | A bot is approaching. Jump immediately. |
| [FPS](https://github.com/KenneyNL/Starter-Kit-FPS), Godot | `tour 210` | Two weapons, four drones and a 30-second route between floating islands. |
| [Racing](https://github.com/KenneyNL/Starter-Kit-Racing), Godot | `demo 76` | Steer into the first turn. |
| [3D Platformer](https://github.com/KenneyNL/Starter-Kit-3D-Platformer), Godot | `demo 8` | Jump toward the first coin. |
| [Don't Fall v1.1](https://github.com/MohammadGhaderi0/Don-t-fall/releases/tag/v1.1), Unity 2022 | `wave 240` | Two new rivals have spawned. Roll forward to grow. |
| [Bowling 3D v1.0.0](https://github.com/for5en/unity-bowling-3d/releases/tag/v1.0.0), Unity 6 | `straight 40` | The ball is moving. Tap left or right to curve it. |
| [RocketSlam v1.0.0](unity.md#land-rocketslam), Unity 6 | `coast 66` | Hold thrust immediately to land. |

These examples use pinned builds. Use the
directory containing the Linux executable and `UnityPlayer.so` for Unity.
For Godot, use the exported `.pck` file. The builder checks an adjacent
`Godot_v4.7.1-stable_linux.x86_64` if present, otherwise it downloads the
official engine. Both capture paths validate hashes before running a copy.
They need neither project source nor an editor.

## Set up the desktop

Use x86-64 Linux with Python 3.10+, uv, npm, Node.js 26 and a recent
Chromium with WebGL 2 and Wasm tail calls. The process must be able to
trace its own child and read `/proc/<pid>/mem`. Run only trusted players.
Unity needs Mono, Xvfb and Mesa. Unfamiliar Godot packs also need Xvfb.
From the repository root:

```sh
sudo apt-get install gcc libc6-dev curl wabt mono-mcs libmono-cecil-private-cil xvfb xauth libgl1 libgl1-mesa-dri
npm install --prefix .cache/unity/deps --ignore-scripts three@0.180.0 esbuild@0.25.12
```

The three Kenney kits ship as projects. To reproduce the examples, first
make a compiled fixture with the pinned Godot editor. Replace `blaster`
with `racing` or `platformer` for the other kits. The exporter records the
local pack digest under `.cache/godot4/` and discards the project. Only
the PCK and Linux engine are used for extraction.

```sh
uv run --with unicorn==2.1.4 --with iced-x86==1.21.0 python -B scripts/godot/export.py blaster
```

## Record your own clips

```sh
uv run --with unicorn==2.1.4 --with iced-x86==1.21.0 python -Bu scripts/studio.py \
  --source .cache/godot4/blaster.pck --source /games/island --compile --port 8080
```

Open `http://127.0.0.1:8080/` in one tab. Use a private connection. This
is a single-author tool: other tabs can replace your recording, start
expensive builds and download the last result.

1. Choose **Record**, play, then pause with **P** in Godot, RocketSlam and
   discovered movement games or **Space** in Don't Fall and Bowling 3D.
   Scrub to a frame and resume to replace everything after it.
2. Select **Trim**. The playhead sets the start, or the entire take if at
   the end. Scrub and choose **Set in** and **Set out** to adjust it.
3. Choose **Trim next game**, record and trim again, then **Build both**.
   The desktop restores each start, traces the marked interval, checks
   the recorded observations and trains alternate inputs. Once both builds
   pass, choose **Download HTML**. Reloading recovers the job, not the
   editable timelines. The next build replaces the download.

For one game, omit the second `--source`. To include a previously built
second game, pass its build directory with `--pair` instead. Run under
`xvfb-run -a` for Bowling 3D and RocketSlam. Their Unity 6 players need
a display even in headless mode.

Add `--train` to `--compile` to keep the last build open for playtesting.
Choose **Play & train** and try alternate moves in either game. On a
missing path, play pauses while the compiler resumes x86 at the last
completed tick, traces your move and checks the new module against the
old runs and the new branch. This can take tens of seconds. Failed
repairs leave the previous module intact and use ordinary recovery.

Return to the recorder and **Download HTML** to keep successful repairs
from both games. The file works offline and contains no connection to the
trainer. Only games built in this job can learn, not a `--pair` guest.
Keep the studio running until you download: the next build or shutdown
releases both compilers and their desktop snapshots. `--train --quick`
skips the broad alternate-input sweep and starts with just the seed runs.

Add `--gpu` to `studio.py --compile` or `scene.py` to bind intercepted
graphics for both games. For example, with `libgl-dev` and `libegl-dev`
installed, pair a Godot world with a [trusted Linux Mono game](unity.md#discover-a-unity-cut-without-a-recipe):

```sh
xvfb-run -a uv run --with unicorn==2.1.4 --with iced-x86==1.21.0 python -Bu scripts/studio.py \
  --source .cache/godot4/racing.pck --source "$UNITY_GAME" --trust-unity "$DIGEST" --compile --gpu
```

The recorder still uses its preview geometry. During export the graphics
player repeats the lead-in and samples the marked run, while the compiler
checks the same observations you recorded. Godot needs a world pack, at
least six ticks and enough motion to [identify the camera and models](#drive-draws-from-memory-instead-of-mesh-observations).
The scored Squash and FPS adapters don't support this mode. For Unity use
discovered movement controls. Add `--unity-graphics measure` to keep the
Godot graphics but use only measurements for Unity. Only capture graphics
you have permission to use. Existing build directories keep their views.

With `--compile`, the [recorder](../scripts/native/recording.py) holds
a private copy-on-write snapshot every 120 frames on Linux x86-64. The
compiler starts from the closest preceding snapshot, advances to the in
point and traces from there. This preserves the physics state of the
actual throw or landing. Starting a new recording during a build keeps
only the snapshots needed by that build. The snapshots stay on the host
and cost memory as the game changes pages. They aren't saved in the HTML
or the input file.

Without `--compile` the recorder only saves inputs. Loading inputs,
resuming a rewound desktop take or warming new managed code can still
require a fresh launch. Physics contacts can differ. The compiler refuses
an export if the selected observations don't match the original take.

Use `--quick` only to preview a recording. It tries fewer alternate
inputs, but still holds each available axis direction for up to 300
frames from the start. For selections longer than 180 frames it also
tests sustained changes of direction. For discovered Unity movement games,
both modes try reversing after each single-axis input in the first second.
Full builds also try a one-frame pause between directions.

A rebuild can play the exact move that stopped an earlier cut and still
lose many other moves. It does not inherit the previous module's coverage.
Keep the original download until you have tested the new one.

**Save inputs** downloads a small JSON file containing the buttons and
mouse deltas from frame zero through the out point, the selection and a
digest of the selected observations. **Load inputs** on a fresh recording
replays the file on the desktop and verifies the digest when present.
Recordings are specific to the game build. Save one per game before
closing the tab.

If the original snapshot is gone and you want a **new take** using the
same controls, pass one `--retake` per source, in order. The studio runs
without a browser and prints the path to a new directory's `index.html`.
It saves `take-1.json` and, for a pair of recordings, `take-2.json` there.

```sh
xvfb-run -a uv run --with unicorn==2.1.4 --with iced-x86==1.21.0 python -Bu scripts/studio.py \
  --source .cache/godot4/racing.pck --retake race.json \
  --source "$UNITY_GAME" --trust-unity "$DIGEST" --retake run.json --gpu
```

For discovered Unity movement games, the studio rehearses the controls
before recording so Mono can compile code first reached late in the run.
Physics may change. The studio reports any difference from the saved
digest and verifies the build against the **new** recording. It leaves
the original files untouched. Use **Load inputs** instead if the original
observations must match.

To check a download, give the [offline verifier](../scripts/native/verify-take.mjs)
its corresponding recording files in source order. It uses `agent-browser`
to open the HTML with networking disabled, switch games and compare every
selected input and the digest of the resulting observations. For example:

```sh
node scripts/native/verify-take.mjs collage-15-95-26-103.html blaster-15-95.json native-26-103.json
```

### Teach a clip a move that failed offline

After an estimate, adjustment or rewind, pause and choose **Save missed
move**. For a marked recording the JSON identifies the game, starting
frame and digest of the recorded observations. It contains the original
inputs from the cut through the failure, including the failed input. It
doesn't contain the desktop lead-in, simulation memory or assets. Nothing
is sent automatically.

* In **Play & train**, select the same game and restart with **R**. Choose
  **Train move** and open the JSON. The trainer replays it strictly, stops
  at any gaps to trace the missing code and pauses at the last supplied
  input. Download the updated HTML from the recorder.
* For a fresh build, keep the original **Save inputs** files. Pass each
  report with `--learn`. The compiler matches it to a `marked` take and
  traces the reported branch on x86 alongside the original, even with
  `--quick`. A changed recording or an early game over fails the build.

```sh
uv run --with unicorn==2.1.4 --with iced-x86==1.21.0 python -Bu scripts/scene.py \
  --cut .cache/godot4/racing.pck race.json marked \
  --cut "$UNITY_GAME" run.json marked --trust-unity "$DIGEST" --gpu \
  --learn turn.json --learn jump.json -o .cache/updated.html
node scripts/native/verify-take.mjs .cache/updated.html race.json run.json turn.json jump.json
```

The verifier checks both desktop recordings, then runs each report in a
fresh offline guest with no recovery. A report has no reference poses:
this checks that the exact inputs now run, not that every possible move
afterward works. Rebuilding from inputs still requires a reproducible
desktop run. Use the live trainer while the original snapshot is available
for scenes where a fresh launch changes the physics.

## Build and recut

```sh
uv run --with unicorn==2.1.4 --with iced-x86==1.21.0 python -Bu scripts/scene.py \
  --cut /games/squash/index.pck score 1524 \
  --cut /games/island wave 240 -o .cache/encounter.html
```

Initial training runs six workers and can take tens of minutes per game.
The command prints a private build directory for each game. Pass that
directory instead of the installation to choose another frame in seconds.
The keys in `references.json` are the available routes. Frame zero is the
opening; the last valid start is one step before the route ends. Omit the
second `--cut` to export a single game.

`score 1524` starts 25.4 seconds into the rooftop run. To **extract only
an interval**, supply the installation and `START:END` instead. The
desktop runs the first `START` inputs before capture. The downloaded
game runs for at most `END - START` frames. For a recording, `marked`
uses its saved range and checks its digest. A different range has no
recorded digest to compare.

```sh
uv run --with unicorn==2.1.4 --with iced-x86==1.21.0 python -Bu scripts/scene.py \
  --cut .cache/godot4/blaster.pck tour 1680:1800 \
  --cut /games/island native-26-103.json marked -o .cache/finale.html
```

The [selector](../scripts/native/moment.mjs) compares the chosen route
word for word against native observations. At the requested frame it
creates a fresh Wasm instance, applies the memory and register changes,
and checks the remaining frames on the restored instance. An invalid
selection or failed check leaves the destination HTML untouched.
Keep builds and exports private: they contain translated engine and
library code and fragments of process memory. A game's license doesn't
automatically cover its engine or third-party content.

## Make a two-round challenge

Use the [desktop setup](#set-up-the-desktop) above with Don't Fall v1.1
and the exported Godot FPS pack. Set `ISLAND` to the directory containing
the Unity player. This makes **On the Edge** from the first seven seconds
of `giant` and four seconds of `tour`:

```sh
xvfb-run -a uv run --with unicorn==2.1.4 --with iced-x86==1.21.0 python -Bu scripts/scene.py \
  --quick --challenge scripts/challenge/on-the-edge.json \
  --cut "$ISLAND" giant 0:350 --cut .cache/godot4/blaster.pck tour 0:240 \
  -o .cache/on-the-edge.html
```

Omit `--quick` for more practice. Set `FALL_BUILD` and `RAID_BUILD` to
the first and second **Reuse this build** directories the command prints.
Reverse the cuts and change the objectives to make **Power Play** without
tracing either installation again:

```sh
python3 scripts/scene.py --challenge scripts/challenge/power-play.json \
  --cut "$RAID_BUILD" clip 0 --cut "$FALL_BUILD" clip 0 -o .cache/power-play.html
```

Open either file in desktop Chrome. Watch the example fail and rewind,
or press a movement key to skip straight to the decision. **R** resets
the round, **P** pauses, **,** and **.** step through your attempt and
**F1** parks the current round while you play the other. Move after a
rewind to replace the rest of the run. **M** toggles sound. Both wins
bring up the attempt counts and a choice of which decision to replay.

The [challenge file](../scripts/challenge/on-the-edge.json) lists the
rounds in cut order. `at` counts recorded inputs before takeover, relative
to the start of the interval. `replay` replaces the rest with pairs of
`[frame count, input mask]`. For example, `[1, 20]` jumps while moving
forward for one frame. The export runs both paths in the same strict
WebAssembly player: the example must lose and the unedited recording must
win, both after the decision. A bad example or missing path leaves the
previous export intact.

| Game | Goal | What counts |
| --- | --- | --- |
| Don't Fall | `survive` | Stay on the island through the last frame. |
| Don't Fall | `grow` | The player's observed radius reaches `radius`. |
| Sky Raid | `land` | Finish with `hold` consecutive frames inside the horizontal `radius` of `center`, within `tolerance` of its eye height. |
| Sky Raid | `score` | The game reports at least `count` drones down. |

The island uses simplified shapes and synthesized sounds. The landing
marker and prompts belong to the collage. Neither controls the simulation.
These rounds never estimate a frame or release a key to continue. If a
move is missing, **Save missed move** downloads the inputs through the
failed step. To [train a repair](#teach-a-clip-a-move-that-failed-offline)
with `--learn`, build from `marked` studio recordings so the report can
identify its exact source. `verify-take.mjs` accepts both the scored HTML
and the ordinary editor export.

## Play the cuts

Open the HTML directly. **F1** switches games, **R** returns to the
selected start, and **M** downloads that game's current moment. Reopening
or saving again restores both guest stacks, the parked worker's registers
and the solver state without replaying the inputs that led there.

- In **Sky Stomp**, move with **WASD** or the arrows and jump with **Space**.
  Land on the red bots. A side hit ends the run. **P** pauses and resumes.
- In **Sky Raid**, drag to aim, fire with **F** or a click, switch with
  **Q** and jump with **Space**. Choose **Mouse look** to lock the cursor.
  **P** pauses all Godot cuts. Racing and Platformer use **WASD** or arrows.
- In **Don't Fall**, turn with **A/D** and roll with **W/S**. In **Bowling
  3D**, use **A/D** to steer. **Space** pauses or resumes either Unity game.
- In **RocketSlam**, hold **Space** to brake. **P** pauses and resumes.

Select an opening and choose **Watch run** to feed the live engine a
sample sequence of inputs. Steer or click **Take control** to branch.
Pause your own run or the sample, or let it end, then drag the timeline.
Use **,** and **.** to step a frame at a time. **Play from here** replaces
the future with your new inputs. **Save moment** leaves the timeline intact
and exports the selected frame, even if the original run ended in a loss.

To edit a pair, pause each game at the frame you want, then choose **Save
moment → Save both games**. The active game opens first. Press **F1** in the
download to start the other game at its own selected frame. If one game
has ended, rewind it first. You can also save just the current game with
**M** and leave out the other module entirely.

The timeline records each observation locally and takes a sparse memory
checkpoint every 45 frames. Dragging previews the observation. Playing or
saving restores the nearest checkpoint and runs the intervening steps
silently. Saving a moment does not include your timeline. **Trim → Save**
includes the selected inputs for watching and branching. Trimming offline
keeps the existing Wasm module and assets. Only desktop extraction retraces
the smaller interval.

## Try another 3D pack

For a pack you trust, pass `--trust-pck` with its exact SHA-256 digest.
This **executes game code as your user**. A digest pins the input. It
doesn't make an unknown game safe. Use a disposable environment. Wrap the
studio in Xvfb for mouse capture. `scene.py` sets it up automatically.

```sh
xvfb-run -a uv run --with unicorn==2.1.4 --with iced-x86==1.21.0 python -Bu scripts/studio.py \
  --source /games/example.pck --trust-pck "$TRUSTED_SHA256" --compile
```

The [shared observer](../scripts/godot/world.gd) used by Racing and
Platformer expects a playable main scene and a perspective camera. It
accepts a single character or rigid body. With several bodies, exactly one
must be an ancestor of the active camera. It discovers the actions bound
to WASD, arrows, Space and Shift, plus first-person mouse movement. Each
60 Hz input frame covers one or two physics steps (60 or 120 Hz).

The mesh view reads meshes, GridMaps, basic materials, camera and object
transforms, a numeric label and Ogg sounds. It reserves up to 16 extra
poses for new copies of loose props. A copy must be a single-surface mesh
directly under a non-player rigid body and share the opening mesh and
material. All poses and audio channels must fit in one 4 KiB observation.
Other new meshes and copies beyond that budget still interact in the
simulation but won't appear. Menus, custom shaders, skinning and streaming
can require a different observer or renderer.

### Record two games without recipes

For example, use the published [RigidBody Character 3D pack](https://godotengine.github.io/godot-demo-projects/3d/rigidbody_character/index.pck)
and the `Ubuntu` directory from [Unity Minigames v1.0.0](https://github.com/PresidenteOG/unity-minigames/releases/tag/v1.0.0).
These are the digests of the tested builds. The demo URL can change.
Check both sources before trusting them and keep the result private.
This example uses the Godot mesh view and captures Unity's OpenGL draws
at export. Install `libgl-dev` and `libegl-dev` for the latter, or drop
`--unity-graphics gpu` to keep the recorder's physics view.

```sh
xvfb-run -a uv run --with unicorn==2.1.4 --with iced-x86==1.21.0 python -Bu scripts/studio.py \
  --source /games/index.pck --trust-pck 59b90368739ce06c6e0e3640e76a1067a00ce6ca5a04dd5ce6490da2b46405eb \
  --source /games/Ubuntu --trust-unity bf874a128bab9294e7cea95940ce0d7cfabf9b4826a939d4b1f134cfb8ca7b60 \
  --compile --unity-graphics gpu
```

Hold **D** to push the yellow cube, then pause with **P**. Trim from just
before contact and choose **Save inputs**. Use **Trim next game** to roll
right in Unity (titled *My project*), pause, trim and save its inputs too.
Choose **Build both**, then **Download HTML**. Open the file offline and
choose **Watch run**. Hold **D** and tap **Space** before contact to jump
instead of pushing the cube. Press **F1** and try reversing with **A** in
Unity. To compare both original runs with the recorder, pass the two saved
JSON files in source order to the verifier with `agent-browser` installed:

```sh
node scripts/native/verify-take.mjs pair.html blocks.json corridor.json
```

### Use the game's OpenGL draws

For Racing and 3D Platformer, `--gpu` replaces CPU mesh and material
extraction with the [desktop GL tracer](slicing.md). After exporting both
packs as above, build the two cuts and combine them:

```sh
sudo apt-get install libgl-dev libegl-dev
for game in racing platformer; do
  xvfb-run -a uv run --with unicorn==2.1.4 --with iced-x86==1.21.0 python -Bu scripts/godot/build.py \
    --gpu --source ".cache/godot4/$game.pck" --out ".cache/$game-gl"
done
uv run --with unicorn==2.1.4 --with iced-x86==1.21.0 python -Bu scripts/scene.py \
  --cut .cache/racing-gl demo 0 --cut .cache/platformer-gl demo 0 -o .cache/intercept.html
```

Add `--bundle-only` to the builder to reuse a verified world simulation
in `--out`. Keep the same `--source`: a second Godot process renders the
opening pose with small, distinct offsets on each object. The [binder](../scripts/godot/gpu.py)
finds those matrices in shader inputs by value, then replaces them with
live Wasm poses in the shadow, depth and color passes. The renderer also
submits all 154 Racing track cells so turns can reveal offscreen road.
All 24 Racing and 52 Platformer objects matched. Across six poses per game
without the HUD, the largest frame-mean absolute difference from desktop
GL was 1.54 per RGB channel on a 0–255 scale.

This offline path shares WebGL 2 replay with Unity. Godot still supplies
poses, visibility and grid batches. It requires one OpenGL context,
WebGL-compatible shaders and rigid objects. The camera can move, but
the builder rejects recorded rotation or zoom and missing object draws.
New objects, skeletal animation, time-varying shader effects and changes
to lights are outside this single-frame capture. It doesn't intercept
Vulkan or Direct3D.

### Drive draws from memory instead of mesh observations

Use `--memory-poses` instead of `--gpu` to discover which parts of the
running simulation control a rigid scene. Start in a fresh directory:
the simulation omits camera and mesh transforms from its observation page.

```sh
xvfb-run -a uv run --with unicorn==2.1.4 --with iced-x86==1.21.0 python -Bu scripts/godot/build.py \
  --quick --memory-poses --source .cache/godot4/racing.pck --out .cache/racing-memory
```

Add `--window demo 155 310` to start partway through the drive. The
graphics process replays the first 155 inputs before sampling. The
simulation starts directly at the selected checkpoint. Only the private
build directory keeps the lead-in for later graphics calibration. Select
at least six ticks and include enough motion to distinguish the bindings.

The graphics launch and the stripped Wasm simulation play the same controls
on the same clock. The [binder](../scripts/slices/bindings.py) groups GPU
draws by geometry, finds a [perspective camera](slicing.md#find-the-perspective-camera)
and compares their transforms with [live Wasm memory](../scripts/native/poses.mjs).
It checks sets of poses across ticks because the renderer can reorder draws.
For disappearing objects it looks for a byte at the same offset relative to
each instance's transform that predicts visibility throughout the samples.
This is a heuristic: memory reuse or a different route can fool it.

The browser gets one opening GPU submission and the memory offsets. Each
step reads the current transforms and visibility from the guest, including
after a rewind or a change of input. A turning camera also updates the sky,
light directions and shadow axes. A changing field of view updates the
projection and its inverse. No sequence of recorded poses is needed.

| Game | Discovered bindings | Worst frame-mean RGB error / 255, 11 samples each |
| --- | --- | ---: |
| Racing | Follow camera and six moving car parts | 1.61 |
| 3D Platformer | Follow camera, 28 objects including pickups, 15 visibility tests | 2.56 |
| First Person Starter | Turning camera and variable field of view, no moving models | 3.55 |

On separate inputs, all 597 visible object transforms checked against
desktop GL matched exactly. A build with the scene observer agreed on all
126,840 Platformer visibility checks across 4,530 ticks.

Start at the opening and trim after capture. The binder needs a moving
camera, a single perspective uniform block and full float transforms in
the stripped guest. Motion and pickups absent from the sample route can
go undetected. New spawns, particles, skid marks and skeletal animation
are outside the rigid opening draw set. Godot still supplies controls,
player status, audio and culling setup. [Unity Bowling](unity.md#drive-bowling-from-wasm-memory)
also reads poses directly from Wasm, using position and quaternion records
instead of full matrices. [Kapara](unity.md#kaparas-graphics-come-from-the-running-player)
binds intercepted draws to simulation snapshots.

To pair the two engines, build Platformer and Bowling with `--memory-poses`.
Use the two build directories directly:

```sh
python3 scripts/scene.py --cut .cache/bowling-memory straight 0 \
  --cut .cache/platformer-memory demo 0 -o .cache/cross.html
node scripts/unity/verify-browser.mjs "file://$PWD/.cache/cross.html" \
  .cache/bowling-memory/references.json .cache/platformer-memory/references.json
```

For a [recipe-free Unity cut](unity.md#discover-a-unity-cut-without-a-recipe),
substitute `.cache/discovered` for `.cache/bowling-memory`. To build and
pair directly from a trusted installation, use the installation directory
as `--cut` and pass `--trust-unity SHA256` once per Unity installation.
This opts all Unity installations in that command into discovery, even
when the executable name matches a known recipe. Prebuilt cuts need no
trust flag. For discovered keyboard steering, use a single starting frame
and trim offline. For movement, use `neutral` instead of `straight`, or
[extract a later interval](unity.md#cut-a-later-movement-interval).

For example, record movement from two Linux Mono players, then rebuild
from the two **Save inputs** files. Run only installations you trust:
the desktop runs their code as your user. Set `A` and `B` to the player
directories, and `SHA_A` and `SHA_B` to their verified installation hashes.

```sh
xvfb-run -a uv run --with unicorn==2.1.4 --with iced-x86==1.21.0 python -Bu scripts/studio.py \
  --source "$A" --trust-unity "$SHA_A" --source "$B" --trust-unity "$SHA_B" --compile --unity-graphics gpu
uv run --with unicorn==2.1.4 --with iced-x86==1.21.0 python -Bu scripts/scene.py \
  --cut "$A" first.json marked --trust-unity "$SHA_A" --cut "$B" second.json marked --trust-unity "$SHA_B" \
  --unity-graphics gpu -o .cache/takes.html
```

The recorder previews live physics. **P** pauses. `--unity-graphics gpu`
captures the selected scene at build time and requires permission to use
the artwork. Use `--unity-graphics measure` for primitives or omit the
option for the physics view. Both commands accept a single source too.

Repeat `--cut` for more than two games to [cycle through them with
F1](unity.md#play-the-five-movement-cuts). The browser verifier accepts
one reference file per cut in the same order.

## What runs in the Godot cut

The [rooftop observer](../scripts/godot/observe.gd) loads the pack's configured
scene in the headless player, seeds the run, discovers the input map and
tracks live character bodies. It supplies frustum enter/exit signals that
the headless renderer would otherwise omit. The game's own scripts handle
movement, enemy spawns, collisions, scoring, animation and removal. The
rooftop, robots and sounds are new. The view follows the observed camera,
body transforms and animated pivots.

The [FPS observer](../scripts/godot/blaster.gd) instead recovers the
pack's geometry, sky, weapons, effects and eleven Vorbis clips. The game
still decides hits, damage and enemy removal. Its WebGL lighting is an
approximation. The Unity island uses simplified geometry, measured
lighting and synthesized cues triggered by the game.

A [preload shim](../scripts/godot/checkpoint.c) finds
`Main::iteration` on the live stack, intercepts the clock and stops the
player. A condition signal turns into a worker handoff only after the
producer releases the queue lock. The [same compiler](../scripts/native/sparse.py)
as the [Unity cuts](unity.md#lift-the-native-simulation) then translates the
engine, script interpreter, Jolt physics and worker paths into Wasm. The two
threads take turns in one memory. A 60 Hz frame covers two physics steps
on the rooftop and one in the other Godot examples.

Godot and marked Unity cuts [probe alternate inputs](../scripts/native/survey.py)
in Wasm against private copies of the original pages. When an input
reaches uncompiled code or a missing page, the compiler replays up to
**before** that frame. It transfers both threads' registers, the scratch
stack and changed pages back to the x86 emulator. It traces up to 24
frames per new address and checks those observations on the next pass.
This avoids tracing hundreds of already covered frames at each miss.

Once every required route passes, the builder tries up to 192 more
takeovers in the same private Wasm module. It recombines the controls it
already tested, varying how long each input lasts. This can reach different
table entries without taking a new branch. If a sample hits missing code
or a missing page, the builder keeps the reads up to that point.

During those takeovers, each survey worker records which frame last read
each newly observed byte. The builder picks frames with the most new bytes
and tries up to 96 variations, changing a short stretch of input leading
into each frame. For example, releasing a button earlier can change an
index into a physics table. The frame markers stay on the build machine.

The compiler follows x86 address calculations across branches and register
copies. At a join it keeps only definitions shared by all known incoming
paths. Across a call it follows only registers the System V convention
requires the callee to preserve. It recognizes indices bounded by a low-bit
mask, the high half of an unsigned multiply or an unsigned remainder.

The private survey samples the last lookup per instruction per completed
step, at the load itself. It groups indices only when the instruction,
table base and bound agree. Between two observed indices, the builder
checks entire aligned slots against the original checkpoint. It marks a
slot valid only if every byte is zero. Missing pages, nonzero gaps and
slots outside the sampled range still require actual reads.

The compiler also recognizes pairs of `lea` instructions that select a
record by index. For example, a collision query may compute a tree node's
address, call a helper and skip the node's child fields. The survey records
when it computed those addresses, as well as slots next to table lookups.
For addresses still unread on captured pages, the builder tries up to 96
more input variations starting just before those frames. A predicted address
alone never makes a byte readable. The profiler stays out of the player.

For a conditional jump with an uncompiled destination, the survey also
keeps the input and frame that came closest to the decision boundary.
It measures the difference between compared numbers or counts the bits
set by a mask test. It compares distances within each jump, skips common
decisions whose distance never changes, and also tries rarely reached
decisions without a measurable distance. It never forces the jump.

The builder tries up to 96 control variations around those frames.
Several jumps can favor the same stretch of play, so it also tries up to
48 variations starting from randomly chosen samples. Each matches the
length of a directed variation. The builder changes the controls and
their hold times only within the last 132 frames. A fixed seed makes
the choices repeatable.

All practice rounds share a budget of 16 distinct addresses that stopped
play. The builder keeps the original samples first, then the directed
variations. Random variations can only fill unused slots. This keeps a
random run from displacing the input that reached a rare branch.
Within each group the builder prefers addresses that blocked more runs,
breaking ties by the earliest failed frame. For each address it resumes
one run on x86 for up to 24 frames. It skips unsupported runs and keeps
the expanded module only if the stripped build matches both the required
survey and the new x86 frames. Those short checks do not count as
verified full routes.

The builder retains the initial bytes the runs read and compares the
stripped module with the full-page survey. Some instructions update just
one field in a byte. For example, after replacing the low five bits, the
player can test bit four even if it never saw the original byte. The guest
can also push that register onto either thread's stack for alignment and
then discard it. In strict playback, testing an unknown bit or reading the
whole byte still stops the run, including on the stack.

Separate controls compare observations with emulated x86 from the start
of the cut and the chosen run with the desktop CPU. These checks do not
prove every input is covered. A new path can still hit a missing block or
depend on an unobserved byte. Capture, input mapping, visibility and
rendering still need engine or game knowledge.

## Stress-test a finished slice

Use the private build directory that `scene.py` prints after **Reuse this
build**, containing `cut.json` and `step.wasm`. The studio's temporary
directory goes away after the download is packed. To retain a build from
the studio, use its saved input file with `scene.py` and `marked`.

```sh
python3 scripts/native/survey.py BUILD --save-miss first.json
```

The survey tries 240 input sequences by default. Some start at the opening;
others follow the recorded run before branching for up to 240 frames. Use
`--seed` to try a different set. A normal loss ends a sample successfully.
An uncaptured address counts as a miss and makes the command exit with
status 1. A clean run only establishes coverage for those samples, not
agreement with the desktop game.

`--save-miss` writes the earliest failing sequence to a new file. For a
marked recording use [Train move or `--learn`](#teach-a-clip-a-move-that-failed-offline).
For an opening cut you can also use **Load inputs** in the recorder. A
later cut without a recording digest can't export a report.

### Test optimistic execution against the desktop

For a cut starting at the opening, supply the matching pinned Godot PCK
or installed Don’t Fall directory. This runs a fresh desktop game for
each strict miss. Start with `--samples 20` for a shorter check.

```sh
uv run --with unicorn==2.1.4 --with iced-x86==1.21.0 python -Bu scripts/native/survey.py \
  BUILD_FPS --test-optimism .cache/godot4/blaster.pck
```

The experiment modifies a temporary copy of the stripped Wasm. It keeps
the original inputs and checks four policies:

| Policy | What the guest does at a miss |
| --- | --- |
| NOP | Ignore a conditional jump to missing code when the next block exists. |
| Either branch | Also take a known jump when the next block is missing. |
| Zero bytes | Read missing bytes as zero on mapped pages, keeping branches strict. |
| Combined | Allow both branch substitutions and zero bytes. |

Unmapped pages, unknown indirect targets and execution limits still stop
the run. The experiment records which guesses each frame required, so
stricter policies count a stop at their first disallowed guess.

**Crossed** means the missed tick returned a valid observation. The other
three counts partition the runs: every observation matched bit for bit
through the end of the sample or normal game over, playback finished with
a difference, or execution stopped. The survey excludes runs that already
differed before the miss. Matching observations cannot prove hidden state
is intact. Strict misses still give exit status 1, even if every retry
matches. The survey measures the policies without the interactive player's
guess limit, lookahead or rollback.

## Continue past a missing path

The interactive player discards the interrupted Wasm guest. It tries a
connected desktop or live trainer first when configured. Downloads run
offline. Strict checks and coverage surveys never guess or adjust inputs.

* **Connected play** keeps the original input. Start the studio with one
  full build directory (`cut.json` and `step.wasm`) per installation:

  ```sh
  uv run --with unicorn==2.1.4 --with iced-x86==1.21.0 python -Bu scripts/studio.py \
    --source .cache/godot4/blaster.pck --play BUILD_FPS \
    --source /path/to/DontFall --play BUILD_ISLAND --port 8080
  ```

  The browser runs Wasm until a miss. It then sends the button and mouse
  history to the same server. The desktop replays it from the opening.
  The browser checks a digest of **every previous observation** before
  accepting the missed step. This checks visible state, not hidden memory.
  If the replay agrees, the desktop simulates the rest of that run and
  the browser keeps rendering. Rewind and reconnect repeat the check.
  Pause to **Save inputs** for the recorder. Restart to return to Wasm.
  A desktop branch cannot be saved directly as playable HTML.

  Use a private server with one active player per track. Bowling, cuts
  with a discarded lead-in and saved memory snapshots cannot use this
  mode. Downloaded HTML never carries the desktop connection.
* **Estimated play** retries the original move offline on a fresh copy.
  A conditional branch with one missing destination can use the captured
  destination. Missing bytes on mapped pages read as zero. The player
  allows up to 32 such guesses per tick. It tests up to ten more ticks
  with controls held on another copy before showing the first estimate.
  New inputs replace the lookahead. Unmapped pages, unknown indirect
  calls, syscall guards and the block limit still stop that copy.

  A plausible result can still be wrong, including a change in health.
  All subsequent frames stay labeled **Estimated play**. You can save
  inputs if the full history is available. For playable HTML, rewind or
  trim back to the last frame before the estimate, including in a pair.
* **Automatic rollback** discards the entire estimated branch on a trap,
  invalid observation or exhausted guess budget. From the last strict
  frame, the player tries releasing aim, actions or movement for up to
  eight ticks within the previous second. It tests each adjustment with
  the same lookahead, without guesses. It then replays later inputs as
  far as strict execution allows, without repeating earlier sounds.
  If no adjustment works, it rewinds up to one second and pauses for a
  different move. **Save missed move** keeps the original inputs through
  the fault for opening cuts and marked recordings with an input history.
* **Live training** expands the Wasm itself. Use the trainer below instead
  of `--play` when the recovered path needs to work in an offline export.

To check a known gap, run `node scripts/native/verify-recovery.mjs URL_OR_HTML
first.json desktop` with `agent-browser` installed. Use the `--save-miss`
recording from the same build. For an offline file, replace `desktop` with
the expected `estimate`, `adjust` or `rewind`. Use `rollback` with a tape
that continues through a later fault and catches up to that tick. The check
confirms that strict replay traps and interactive playback retains the
original input recording.

## Repair a new input while you play

Keep the stopped Godot player available to the [same local trainer as
Unity](unity.md#repair-missing-paths-while-playing):

```sh
uv run --with unicorn==2.1.4 --with iced-x86==1.21.0 python -Bu scripts/godot/build.py --serve 8080 --on-demand
```

Open `http://127.0.0.1:8080/` once it starts listening. `--on-demand`
trains the opening routes only. Omit it for a slower build with fewer
interruptions. On a coverage trap the browser sends just the input sequence
to the local process. It reproduces the miss, traces the new path on x86,
and checks the expanded module against the old and new observations.
The browser can pause or switch games during the rebuild. Its clock stops
until it can replay through the failed frame. A downloaded HTML includes
completed repairs but cannot request more.

For a world pack, combine `--serve` with `--gpu` or `--memory-poses`
under Xvfb. Use `--source` and optionally `--window` as in an offline
capture. Camera, object and visibility bindings follow their guest pages
when the trainer expands the module. New code can change the motion of a
captured model, but it cannot add a model missing from the graphics pass.

If an offline file still has the inputs back to the original opening,
**Save missed move** captures the failed input too. Load it in the desktop
recorder. The last two seconds are selected for rebuilding; extend the
recording to continue past the miss. For a marked cut starting later,
[train the move relative to its checkpoint](#teach-a-clip-a-move-that-failed-offline)
instead. A memory-only save can't reconstruct the earlier inputs.

With `agent-browser` installed, try `node scripts/native/verify-repair.mjs
http://127.0.0.1:8080/ .cache/godot4/live` on a fresh on-demand capture.
It looks for a turn that actually traps, pauses during repair, rewinds,
and crosses the same frame offline while comparing every observed word.
