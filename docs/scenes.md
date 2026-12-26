# Start playing at a frame you choose

`scripts/scene.py` builds a private offline HTML file from one or two
compiled Linux games. Every cut names an installation, a recorded route
and the number of completed frames at which to take control. For example,
`score 1524` starts 25.4 seconds into the rooftop encounter, mid-jump.

| Input | Example route and frame | What is happening |
| --- | --- | --- |
| [Squash the Creeps PCK](https://godotengine.github.io/godot-demo-projects/3d/squash_the_creeps/index.pck), Godot 4.7.1 | `score 104` | A bot is approaching. Jump immediately. |
| [Don't Fall v1.1](https://github.com/MohammadGhaderi0/Don-t-fall/releases/tag/v1.1), Unity 2022 | `wave 240` | Two new rivals have spawned. Roll forward to grow. |
| [Bowling 3D v1.0.0](https://github.com/for5en/unity-bowling-3d/releases/tag/v1.0.0), Unity 6 | `straight 40` | The ball is moving. Tap left or right to curve it. |

These are **three pinned builds**, not a universal importer. Use the
directory containing the Linux executable and `UnityPlayer.so` for Unity.
For Godot, use the exported `.pck` file. The builder checks an adjacent
`Godot_v4.7.1-stable_linux.x86_64` if present, otherwise it downloads the
official engine. Both capture paths validate hashes before running a copy.
They need neither project source nor an editor.

## Build and recut

Use x86-64 Linux with Python 3.10+, uv, npm, Node.js 26 and a recent
Chromium with WebGL 2 and Wasm tail calls. The process must be able to
trace its own child and read `/proc/<pid>/mem`. Run only trusted players.
Mono, Xvfb and Mesa are needed only for Unity. From the repository root:

```sh
sudo apt-get install gcc libc6-dev curl wabt mono-mcs libmono-cecil-private-cil xvfb xauth libgl1 libgl1-mesa-dri
npm install --prefix .cache/unity/deps --ignore-scripts three@0.180.0 esbuild@0.25.12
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

The [selector](../scripts/native/moment.mjs) compares the chosen route
word for word against native observations. At the requested frame it
creates a fresh Wasm instance, applies the memory and register changes,
and checks the remaining frames on the restored instance. An invalid
selection or failed check leaves the destination HTML untouched.
Keep builds and exports private: they contain translated engine and
library code and fragments of process memory. A game's license doesn't
automatically cover its engine or third-party content.

## Play the cuts

Open the HTML directly. **F1** switches games, **R** returns to the
selected start, and **M** downloads that game's current moment. Reopening
or saving again restores both guest stacks, the parked worker's registers
and the solver state without replaying the inputs that led there.

- In **Sky Stomp**, move with **WASD** or the arrows and jump with **Space**.
  Land on the red bots. A side hit ends the run. **P** pauses and resumes.
- In **Don't Fall**, turn with **A/D** and roll with **W/S**. In **Bowling
  3D**, use **A/D** to steer. **Space** pauses or resumes either Unity game.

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
silently. The exported checkpoint stands on its own. No timeline or user
input log goes into the download.

## What runs in the Godot cut

The [observer](../scripts/godot/observe.gd) loads the pack's configured
scene in the headless player, seeds the run, discovers the input map and
tracks live character bodies. It supplies frustum enter/exit signals that
the headless renderer would otherwise omit. The game's own scripts handle
movement, enemy spawns, collisions, scoring, animation and removal. The
rooftop, robots and sounds are new. The view follows the observed camera,
body transforms and animated pivots.

At physics tick 70, a [preload shim](../scripts/godot/checkpoint.c) finds
`Main::iteration` on the live stack, intercepts the clock and stops the
player. A condition signal turns into a worker handoff only after the
producer releases the queue lock. The [same compiler](../scripts/native/sparse.py)
as the [Unity cuts](unity.md#lift-the-native-simulation) then translates the
engine, script interpreter, Jolt physics and worker paths into Wasm. The two
threads take turns in one memory. A 60 Hz frame covers two physics steps.

The [builder](../scripts/godot/build.py) probes alternate inputs against
the original memory pages, traces missing paths on x86 and retains the
initial bytes those runs read. It compares the stripped module with the
full-page survey. Separate controls compare observations with emulated
x86 and a 1,800-frame continuation on the resumed desktop CPU. These
checks do not prove every input is covered. A new path can still hit a
missing block or depend on an unobserved byte. Capture, input mapping,
visibility and rendering still need engine or game knowledge.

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

With `agent-browser` installed, try `node scripts/native/verify-repair.mjs
http://127.0.0.1:8080/ .cache/godot4/live` on a fresh on-demand capture.
It looks for a turn that actually traps, pauses during repair, rewinds,
and crosses the same frame offline while comparing every observed word.
