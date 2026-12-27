# Building playable slices

Keep generated directories private. They contain your game data, including
compiled scripts. The repo contains only the tools. Use a separate output
directory for each scene, outside the input tree. For asset-free tests run
`python3 -B -m unittest discover -s scripts/slices` (Python 3.11+).

## Trace game data without an engine adapter

[tracefs.py](../scripts/slices/tracefs.py) mounts a read-only Linux directory
and records the pages the kernel requests, including faults on memory-mapped
archives. `replay` runs the command again with a fresh mount backed only by
the package. You still need the executable and anything outside that tree.
The package provides data, not a browser runtime or a saved game.

On Debian, install `fuse3` and `python3-fusepy` and check that your user
can mount `/dev/fuse`. Point a trusted, foreground command at `{root}`
or use `$SLICE_ROOT` inside a launcher. Keep writable saves, settings and
logs outside the mount. Use a dedicated, stable source directory of regular
files and directories, without symlinks. The mount is not a sandbox:
absolute paths elsewhere on the host still work. To check for accidental
fallback, stage a private copy and move it aside before replay.

For example, with Chocolate Doom 3.1.0 and Freedoom 0.13.0 installed on
Debian, run this from the repository root. The stock timedemo reports its
result on the error path, so the launcher checks both the exit status and
the measured tick count. This needs no game hooks.

```sh
mkdir -p .cache/trace-demo/source .cache/trace-demo/home
cp /usr/share/games/doom/freedoom2.wad .cache/trace-demo/source/
export HOME="$PWD/.cache/trace-demo/home" SDL_VIDEODRIVER=dummy SDL_RENDER_DRIVER=software
demo='/usr/games/chocolate-doom -iwad "$SLICE_ROOT/freedoom2.wad" -mmap -nosound \
  -nomouse -nograbmouse -nogui -1 -timedemo demo1 > "$HOME/timing.log" 2>&1
  test $? = 255 && grep "^timed 2664 gametics " "$HOME/timing.log"'
python3 scripts/slices/tracefs.py record .cache/trace-demo/source .cache/trace-demo/pack -- sh -c "$demo"
mv .cache/trace-demo/source .cache/trace-demo/hidden
python3 scripts/slices/tracefs.py replay .cache/trace-demo/pack -- sh -c "$demo"
```

`manifest.json` preserves directory entries, original file lengths and a
map from file offsets to offsets in `pages.bin`. Unread files have metadata
only. Identical pages share storage. The mount disables speculative kernel
readahead, but a buffered read or engine preload can still pull in extra
data. A hole raises `EIO` (possibly `SIGBUS` for a mapping). The wrapper
reports the first missing path and half-open byte range and fails even if
the game ignores the error. To add coverage, run `record --include OLD_PACK
SOURCE NEW_PACK -- COMMAND ...` against the original tree with the new
inputs. It checks previously kept bytes against the source, leaves the old
package untouched and writes a new union. Recheck both routes.

### What the same tracer kept across three engines

Each row uses one training route from startup, then a second input route
without repacking. Sizes include the index, before compression. The games
ran in fresh processes with the staged data directory moved aside for
replay. The existing [native](native.md) and [Unity](unity.md) probes drove
input and compared output independently of the filesystem.

| Data tree and training scene | Files read | Source → package | Byte-identical outputs across both routes |
| --- | ---: | ---: | --- |
| Neverball 1.6, Bank turn | 56/1,170 | 118.98 → 1.81 MB | 157 OpenGL draw logs and both pairs of initial and final images |
| Freedoom 2 WAD, Concourse | 1/1 | 28.79 → 7.79 MB | 239 software framebuffers and clocks |
| Kapara 0.0.5, Unity `Kapara_Data`, finish | 93/124 | 40.13 → 26.80 MB | 1,641 gameplay ticks and eight camera images, including the dodge route |

The SDL runs disabled audio. Kapara's data tree included Mono and the
instrumented managed assemblies. Unity read all 13.44 MB of one `.resS`
file. The filesystem cannot tell which loaded resources reached a draw.
Conversely, a filename-only trace of Freedoom would retain the entire WAD.
Loading map 23 from the map 1 package failed at offset 6,393,856. Extending
the package to 8.39 MB reproduced both maps' reference framebuffers.

## Trace OpenGL resources at draw time

[tracegpu.py](../scripts/slices/tracegpu.py) records which GPU objects a
scene references, including objects created during loading. `record` writes
a text event stream without copying pixels, shader source or mesh data.
Only `capture` copies resources. Neither maps GPU objects to file offsets.

On Linux install `gcc`, `libgl-dev` and `libegl-dev`. For a 32-bit x86
game on amd64 add `gcc-multilib`, `libgl-dev:i386` and `libegl-dev:i386`
and pass `--i386` before the output path to `record`, `probe` or `capture`. Run a
trusted foreground game with a fresh output path. The wrapper compiles and
preloads a [small observer](../scripts/slices/tracegpu.c) into the process.
For example, with Debian's Neverball installed, play a few seconds and quit:

```sh
mkdir -p .cache
python3 scripts/slices/tracegpu.py record .cache/ball.gl -- /usr/games/neverball -l map-easy/easy.sol
python3 scripts/slices/tracegpu.py report .cache/ball.gl > .cache/ball.json
python3 scripts/slices/tracegpu.py report --start 10 --stop 20 .cache/ball.gl
```

By default each swap ends an interval. Use `--boundary read` for offscreen
captures where `glReadPixels` ends each sample. These are API calls, not
simulation ticks. The zero-based range includes `start` and excludes `stop`.
Without a range the report includes all events, even without swaps.

`created` counts generated object names across the whole run. `used` counts
distinct lifetimes referenced in the selection. `texture:22@3` means the
third allocation of texture name 22. `resources` distinguishes textures
sampled by active shader uniforms or enabled fixed-function units from
framebuffer attachments, blit sources and readbacks. The tracer follows
linked shader stages, enabled vertex arrays, index buffers, uniform blocks
and, on GL 4.3+, shader storage blocks. `clientArrays` counts submissions
using CPU pointers instead of buffer objects. A reference doesn't imply a
visible pixel: a shader may branch or a triangle may be occluded.

`uploadBytes` counts observed texture transfers, excluding row padding.
`usedUploadBytes` counts **all** transfers to the selected texture lifetimes,
including earlier mip levels and later overwrites. Neither number measures
file size or GPU memory. Render targets can have no upload at all.

### Test whether unreferenced uploads matter

For a repeatable input and clock, run `probe` in place of `record` with
the original trace and the same command, restoring initial saves and
settings first. It withholds pixel data for unreferenced textures across
the **whole** run, keeping storage allocations. It rejects known gaps,
pixel unpack buffers and changes in the event stream. Compare reference
images separately: identical commands can still draw different pictures.
For an asset-free example with `libsdl2-dev` and Mesa, run
`python3 -B -m unittest discover -s scripts/slices -p test_tracegpu.py`.

The same tracer ran on three Linux games. Each row covers one route from
startup, including menus. The last column measures bytes withheld during
the second run, with the game still reading its original files.

| Game and route | Nonempty draws | Buffers used / created | Programs used / created | Texture bytes referenced / uploaded | Withheld |
| --- | ---: | ---: | ---: | ---: | ---: |
| Neverball, Bank turn | 39,161 | 92 / 129 | Fixed function | 985,728 / 1,248,516 | 21.0% |
| OpenMRac, Speedway | 30,703 | 274 / 832 | 8 / 9 | 11,658,240 / 18,124,460 | 35.7% |
| Kapara, Unity 2018, finish | 2,550 | 4 / 15 | 5 / 49 | 131,300 / 19,083,381 | 99.3% |

For these routes, a separate apitrace run matched the ordered nonempty
draw entry points, blits, swaps, readbacks and texture upload byte counts.
Kapara referenced 39 texture lifetimes, but only three received pixel
uploads. Selecting just its third camera sample (`--boundary read --start 2
--stop 3`) leaves nine texture lifetimes and the same 131,300 upload bytes.

Each game also ran a second input route with its own recording. Against
untraced baselines, both recording and withholding matched all eight Unity
camera PNGs and 1,641 gameplay ticks, plus initial and final images and
488 post-cut frame logs across the two SDL games. As a control, withholding
**every** texture upload on the first routes changed images in all three
games while leaving the GPU event logs identical.

Scope: one desktop OpenGL 3.3+ context via GLX or EGL. Coverage includes
`glDrawArrays`, `glDrawElements`, their basic instanced variants and
`glDrawElementsBaseVertex`. Upload hooks cover 2D images and subimages
(including compressed data and cube faces) and `glTexSubImage3D`.
Check `gaps` and compare against an independent API trace for a new game.
Unhooked calls can be invisible, including indirect draws, compute, named
texture writes and copies. This doesn't cover Vulkan, Direct3D or Metal.

## Find moving transforms without scene names

Add `--poses` to `capture` for a trusted game launched directly by the
tracer. Pick at least five intervals with real motion. For example, using
the [exported Platformer pack](scenes.md#set-up-the-desktop):

```sh
mkdir -p .cache/gpu
home=$(mktemp -d)
xvfb-run -a env HOME="$home" python3 scripts/slices/tracegpu.py capture --poses \
  --frames 12,15,19,23,27,32 .cache/gpu/motion -- "$PWD"/.cache/godot4/Godot_v4* \
  --main-pack "$PWD/.cache/godot4/platformer.pck" --rendering-method gl_compatibility \
  --rendering-driver opengl3 --audio-driver Dummy --resolution 640x400 --fixed-fps 60 --quit-after 35
```

The [matcher](../scripts/slices/poses.py) stops the child before each
selected interval's first intercepted clear or draw. It compares the
second sample's resident private memory with newly seen affine uniforms,
then reads just the candidate addresses at later stops. This requires
Linux `/proc` access to the child and at most 512 MiB of resident writable
anonymous memory. No heap dump goes to disk. Keep `poses.json` private:
its addresses apply only to that process and stay out of `draws.json.gz`.

Each track lists possible float layouts and zero-based draw indices per
sample, starting at the second interval. Geometry and uniform identity
must agree across at least three distinct poses, then predict a new pose
on the last interval. A translation alone must preserve the entire basis.
Ordering may change; identical copies remain candidates. This finds
correlation, not ownership: a render queue can already contain the pose.
It misses culled draws, changing geometry, transforms computed only in
shaders, and matrices packed into uniform blocks.

The same search found 19 tracks in idle Platformer, six car parts while
steering in Racing, and the moving player on both the finish and dodge
routes in 32-bit Unity Kapara. The latter used the existing input and
readback harness; its independent gameplay log wasn't a search input.

### Find the perspective camera

`--poses` also searches full-viewport color draws for a single centered
perspective view. The [detector](../scripts/slices/camera.py) uses no
shader names or engine offsets. In a uniform block it looks for a
projection and two rigid transforms that invert each other. It picks the
view direction that puts more distinct model origins on screen, requiring
at least two and rejecting ties. For a combined view-projection uniform
it checks that a separate eye vector maps to zero clip X, Y and W, with
nonzero Z. Competing views leave the camera unresolved.

When every sample resolves, `poses.json` includes `camera.samples` from
the opening onward: camera-to-world matrices, projection scales and
vertical field of view in degrees. `camera.sources` lists memory matches
that predicted a new final pose. An empty list means the tracer found
the view but couldn't establish a moving memory source.

Racing and Platformer both yielded 40° views from uniform blocks. Kapara
yielded 60° from combined matrices. Its position matched the independent
Unity log bit for bit in all 12 samples across both routes. Only XYZ
matched memory there, insufficient for [full transform playback](scenes.md#drive-draws-from-memory-instead-of-mesh-observations).

## Rebuild selected frames in WebGL 2

`capture` snapshots draw inputs from the running OpenGL game. The offline
inspector runs those draws again in a browser. You can stop at any draw
or jump to the last draw of a pass. This tests the graphics pipeline in
isolation. New gameplay still needs a simulation that updates the draws.

Use the Linux dependencies above, Node 22+ and a recent WebGL 2 browser
with `DecompressionStream` and `Uint8Array.fromBase64`. For example, run
Neverball until it has swapped at least 262 times, then quit normally:

```sh
mkdir -p .cache/gpu
python3 scripts/slices/tracegpu.py capture --frames 166,183,201,261 .cache/gpu/Neverball -- \
  /usr/games/neverball -l map-easy/easy.sol
node scripts/slices/view-gpu.mjs .cache/gpu/frames.html .cache/gpu/Neverball
node scripts/slices/verify-gpu.mjs .cache/gpu/frames.html .cache/gpu/Neverball
```

Choose intervals that redraw the whole image. Swap numbers depend on the
route. Use `--boundary read` instead for full-frame offscreen readbacks.
The output directory must be new. Append more capture directories in the
same order to both Node commands for a multi-game inspector. Open the HTML
directly. Keep it private: it embeds the compressed `draws.json.gz` from
each directory, including game assets and shader code. The separate
bottom-up `.rgba` files stay with the verifier, outside the HTML.

The [recorder](../scripts/slices/frame.h) retains shader sources at link
time, snapshots uniforms, sampler state and the addressed span of each
vertex stream, and rebases indices. It saves sampled images with mip levels
and shares identical byte sequences across frames. For targets written in
the interval, [WebGL](../scripts/native/replay.mjs) allocates attachments
and runs the producing passes and blits. Kapara uses six targets: camera
depth, a tiled shadow map, a shadow mask, multisampled HDR color, its
resolve and final color. The two depth previews brighten near values for
inspection. They never replace the depth textures used by later draws.

### Results on two routes per game

The same renderer handled all three games without game-specific code.
`verify-gpu.mjs` opens the HTML offline with `agent-browser`, reads each
frame in Chromium, visits each pass endpoint, then checks that returning
to the final draw gives identical pixels. It fails if a frame's mean
absolute RGB difference from desktop Mesa exceeds 1 level out of 255.

| Game | Frames | Draws | First route, compressed | Worst frame, mean RGB error / 255 |
| --- | ---: | ---: | ---: | ---: |
| Neverball, fixed function | 8 | 1,213 | 592,689 bytes | 0.2173 |
| OpenMRac, GLSL 330 | 8 | 509 | 4,816,428 bytes | 0.3427 |
| Kapara, Unity 2018, GLSL 150 | 8 | 3,403 | 540,604 bytes | 0.0827 |

The SDL routes used the first training and test branches of Bank turn and
Speedway. Their swap indices were 166, 183, 201, 261 (228 on the second
route) and 300, 329, 401, 481 (450 on the second). Kapara used the six
finish and two dodge readbacks from the [Unity probe](unity.md).

Kapara's 100,000-unit floor crosses the eye plane. Ordinary browser clipping
shifted the shadows and hid the bottom of the player late in the run. For
large transforms with simple vector outputs the viewer uses WebGL transform
feedback to get the vertex shader results, clips triangles against the near
and far planes in double precision, and passes the interpolated outputs to
the original fragment shader. The last frame's error fell from 1.9749 to
0.0522 without editing game geometry.

The same inspector also replays Godot 4.7.1's OpenGL compatibility
renderer. Use a fresh `HOME` so a cached program binary can't replace the
shader link. With the compiled packs from [the scene builder](scenes.md):

```sh
mkdir -p .cache/gpu
home=$(mktemp -d)
xvfb-run -a env HOME="$home" python3 scripts/slices/tracegpu.py capture --frames 8 .cache/gpu/Racing -- \
  "$PWD"/.cache/godot4/Godot_v4* --main-pack "$PWD/.cache/godot4/racing.pck" \
  --rendering-method gl_compatibility --rendering-driver opengl3 --audio-driver Dummy \
  --resolution 960x600 --fixed-fps 60 --quit-after 11
node scripts/slices/view-gpu.mjs .cache/gpu/godot.html .cache/gpu/Racing
node scripts/slices/verify-gpu.mjs .cache/gpu/godot.html .cache/gpu/Racing
```

At swap 8, mean RGB differences were 0.8333 for Racing at 960×600,
0.8881 for Platformer and 0.0688 for Squash the Creeps at 640×400.
Racing at 640×400 narrowly missed the threshold (1.0152), with differences
concentrated on multisampled edges. These are frame comparisons, not
measurements of the games' simulation or of new input.

This is a sampled-frame tool, not a streaming recorder. GPU readback stalls
the game and the packer holds unique resources in memory. Replay covers a
subset of the calls above: the native player's fixed-function shader or
compatible GLSL 150/330/450, floating-point and unsigned integer attributes,
ordinary uniforms, compatible uniform blocks, 2D, cube and 3D samplers
and single-color targets. Each draw retains the block's bytes at its bound
offset, not the surrounding ring buffer. Blocks must have matching layouts
on both drivers. Rasterizer-discard draws are skipped; later draws capture
their output as input streams. HDR rendering needs
`EXT_color_buffer_float` and support for the recorded sample count. It
doesn't reconstruct temporal history, stencil tests or
arbitrary GLSL extensions. Always check a new capture against native pixels.

## Play with reconstructed graphics

One capture at the cut supplies resources for new input. **Rolling start**
switches from OpenMRac to Neverball. **Change lanes** switches from Kapara
to OpenMRac. Press Space to start Kapara, hold W in either native game or
press F1 to switch at any time. Press M to save the current scene alone.

The [native player](native.md#where-the-3d-engine-ends) follows the
executable's live GL calls. It can draw geometry missing from the initial
view if the memory slice includes it. The [Unity player](unity.md#kaparas-graphics-come-from-the-running-player)
instead binds templates to scene objects and recomputes visibility. The
shared renderer can't infer simulation, unseen assets or animation rules
from a frame alone.

| Scene | Input-only browser comparison | Reconstructed mesh draws | Worst sampled mean RGB error / 255 |
| --- | --- | ---: | ---: |
| Speedway | 3,359 frames, 9 routes | 140,258 / 223,408 | 0.345 |
| Bank turn | 370 frames, 4 routes | 55,421 / 55,791 | 0.225 |
| First gates | 5 routes, same win/loss ticks | 10 templates for 200 entities | 0.104 |

The native comparison checks observed state, time and command signatures
every frame, then pixels at the end of each route. The Unity comparison
samples eight camera views. Native draws that don't match a template use
the live buffer path. The counts measure reuse, not frame rate or file size.

Start with the [amd64 sysroot and Python environment](native.md#build-and-play),
the [standalone Kapara GPU build](unity.md#kaparas-graphics-come-from-the-running-player)
and `jq`. Use fresh directories. Select just the first native pair and keep
the imported recipe path absolute when moving the recipe under `.cache`:

```sh
build=.cache/live
jq --arg path "$PWD/scripts/native/opengl.json" \
  '.pairs |= .[:1] | .pairs[0].scenes[1].from = $path' scripts/native/shaders.json > .cache/rolling.json
.cache/lifter/bin/python -B scripts/native/build.py --gpu --linux .cache/linux-amd64 \
  --recipe .cache/rolling.json "$build"
cp -r .cache/unity/kapara/site "$build/scenes/kapara"
magick .cache/unity/kapara/finish-0.png -quality 90 "$build/scenes/kapara/cover.webp"
jq '[.[0], {id:"change-lanes", title:"Change lanes", scenes:[
  {id:"kapara", title:"First gates", entry:"kapara", game:"Kapara", unity:true,
   goal:"Press Space to reach score 50", axis:2, target:50,
   hint:"A/D steer · Space play or pause · R retry", route:[{keys:" ",axis:2,target:50}]},
  .[0].scenes[0]]}]' "$build/pairs.json" > "$build/mixed.json"
node scripts/slices/compose.mjs "$build/scenes" "$build/mixed" "$build/mixed.json"
cp "$build/site/native-source.tar" "$build/mixed/"
tar -rf "$build/mixed/native-source.tar" --exclude=__pycache__ scripts/unity docs/unity.md docs/slicing.md
bash scripts/slices/check.sh "file://$PWD/$build/mixed/collection.html"
```

Serve only `mixed/`, or open its `collection.html` offline. The Unity
input must be a trusted, single-game export, without `--pair`. The
composer embeds that HTML once and shares each native scene by ID. The
collage freezes the inactive frame's clock, releases held inputs and
suspends its audio. Individual saves omit the collage controls and bridge.

## Build from two installations

On Linux, install Python 3.11+ with venv, Node 22.12+, npm, rustup, Go 1.22+,
Git, `agent-browser` with Chrome, ImageMagick 7, curl and unzip. Run the
engine build once, then give the compiler the two inputs and a **new** build
directory. These commands build the mid-level versions of both collages:

```sh
bash scripts/build-deus-ex.sh
python3 -m venv .cache/slice-env
.cache/slice-env/bin/python -m pip install fonttools==4.69.1
.cache/slice-env/bin/python scripts/slices/compile.py '/path/to/Cruelty Squad/crueltysquad.pck' \
  '/path/to/Deus Ex' .cache/build --recipe scripts/slices/moments.json --compact
go run . -dir .cache/build/site -addr 127.0.0.1:8080
# In another terminal:
bash scripts/slices/check.sh
```

The compiler opens each source on a temporary loopback server, plays the
recipe, records its reads and rebuilds it. A fresh browser on a new origin runs the
same probe with access only to the slice. `evidence/` keeps each trace,
pair of screenshots and comparison. `scenes/` keeps the standalone builds.
Serve only `site/`. A failed build leaves the evidence for inspection.

The comparison checks scene identity, starting position, health when
available, advancing simulation and movement in the same direction. It stops
if the mean absolute difference across 8-bit RGB channels in the opening
frames exceeds 4% of full scale. This is a smoke test: it tolerates animation
and frame-rate differences and can miss small defects. Both runs use the
browser engine. They do not measure fidelity against native Windows playback.

### Start the collages partway through a level

The `moments.json` recipe needs no hand-made saves or DevTools steps. For
the original map entrances and uncut geometry, omit `--recipe` and its
argument. Omit `--compact` to retain the full font and mission music library;
that version doesn't require fonttools.

| Scene | Start | Checkpoint | Game data in one build |
| --- | --- | --- | ---: |
| Paradise | Partway down the road | Walk to the intersection | 127 MB |
| Liberty Island | Original pier spawn | Meet Paul | 99 MB |
| UNATCO Training | Saved world with the first door open | Walk down the hall | 82 MB |
| Pharmakokinetiks | Across the courtyard from the patterned door | Approach it, press R and walk in | 124 MB |

To author a different cut, copy the recipe and change the two sequences:

* `approach` runs once during extraction. For Deus Ex the compiler saves the
  world, reopens it and traces the saved package. For Cruelty Squad it moves
  the spawn in the scene file to the observed player position. This preserves
  the original heading but **not** changed world state, messages or elapsed
  time. End the approach standing still on level ground. The geometry box
  starts here, excluding the walk to the new spawn.
* `route` runs on the reference and slice. The browser test also plays it
  on the composed site. It never runs during normal playback. Each step
  holds `keys` (uppercase letters) until the player crosses `target` on
  `axis` (0, 1, 2 for X, Y, Z) or until `ticks` elapse. Omit `keys` to
  wait. Deus Ex also supports `use` (right-click and wait for the named
  mover to open) and `conversation` (wait for a specific dialogue). A
  missing route defaults to 45 ticks of W in the compiler and walking
  straight to the checkpoint in the site test.

The evidence includes the state at each step. The walks can overshoot by a
frame. Check the actual result: restoring a save farther along the pier
restored the view and position but failed to trigger Paul's conversation.
The recipe keeps the original Island spawn for that reason. A new engine
still needs a compatible browser runtime, a way to observe dependencies
and a writer for its slice format.

## Compose the two collages

Use the procedures below with these scene names and destinations. The last
column is the game data retained in one test build, not a download estimate
including browser engines or compression.

| Destination under `.cache/scenes/` | Launch argument | Game data |
| --- | --- | ---: |
| `paradise` | `Level2` | 211 MB of 535 MB |
| `island` | `01_NYC_UNATCOIsland` | 99 MB of 738 MB |
| `training` | `00_Training` | 83 MB of 738 MB |
| `pharma` | `Level1` | 200 MB of 535 MB |

Optionally put a screenshot named `cover.webp` in each scene directory.
Only include files you intend to serve. Build the site, then serve that
directory alone:

```sh
node scripts/slices/compose.mjs .cache/scenes .cache/pairs
go run . -dir .cache/pairs -addr 127.0.0.1:8080
```

On a desktop browser, choose a pair and click Play once both scenes are
ready. Use WASD and click for mouse look. After hours cuts at a point on
the path; in Liberty Island, walk along the dock until Paul talks to you.
In Orientation, walk up to the door, right-click, then walk through. Finish
by leaving the alley. F1 switches at any time. Switches release held inputs,
suspend audio and freeze animation frames and clocks in the inactive scene.
Both engines stay in memory. Restart reloads both. This pause method requires
main-thread, frame-driven engines; timers and workers are not suspended.

`scripts/slices/pairs.json` defines the scene order and checkpoint conditions.
`bash scripts/slices/check.sh` drives both routes with agent-browser against
the running server. It checks that the native conversation and door actually
trigger, the inactive frame stays frozen, audio follows focus, and neither
engine reloads on repeated switches. Pass the site URL as the first argument
for a different port.

### Share downloads across collages

The standalone builds keep their native files. The composed site splits
game data and Godot WASM on content-defined boundaries. Inserting one
resource doesn't shift every later chunk. The packer groups chunks needed
by the same set of files, compresses each group in batches and uses the
SHA-256 of the result as its URL. The browser can reuse blocks across scenes
without downloading data that belongs only to another scene.

One `moments.json` build packed 459,686,695 bytes from 148 files into
152,383,382 bytes in 163 blocks. The loading screen counts compressed
blocks, including any already cached. A cold start needs about 130 MB of
blocks for After hours or 121 MB for Orientation. Playing Orientation after
After hours required only 23 MB of additional blocks in Chrome. These totals exclude
ordinary web files, including the Deus Ex runtime. The browser test reports
actual block transfers and cache hits from Resource Timing. The browser
still reconstructs full files in RAM. Serve `.bin` files as ordinary binary
data, without setting `Content-Encoding: gzip` on them.

This step is engine-independent. `packFiles` takes file paths and returns
copy ranges. `blocks.js` reconstructs them with `DecompressionStream` on
the engine's plain `fetch(path)` calls. Workers, range requests and other
loaders would need a different hook. These blocks contain game data and
must stay as private as the standalone builds.

## Godot 3: observe file seeks, follow references, rebuild the pack

### Use a different game without writing a launcher

For an ordinary Godot 3 export, set `engine` to `godot3`, `pack` to a PCK
path relative to the recipe, `entry` to the `res://` scene, and `actor` to
the player node path relative to that scene. The observer reads the node's
world position each physics tick. No game code or editor project is needed.
The compiler removes the local pack path before publishing the recipe.

For example, export `3d/kinematic_character` and `3d/platformer` from the
[Godot demos](https://github.com/godotengine/godot-demo-projects/tree/023845b0dd31bd37e8cda16b607b3d979c4f52bb/3d)
as standalone Linux/X11 PCKs with Godot 3.5.2. Put `kinematic_character-linux.pck`
and `platformer-linux.pck` together in `.cache/demos/` and run:

```sh
cp scripts/slices/godot-demos.json .cache/demos/
python3 scripts/slices/compile.py .cache/platforms --recipe .cache/demos/godot-demos.json
go run . -dir .cache/platforms/site -addr 127.0.0.1:8080
# In another terminal:
bash scripts/slices/check.sh
```

The example uses two small, mostly single-level games. The compiler kept
17 of 21 and 49 of 56 resources respectively. Most of their data is needed
even for a short walk. The same route, frame and switching checks apply.
Use only trusted games. The WebAssembly engine runs their scripts, including
any calls they make to browser APIs. It needs a directly playable scene, a
`Spatial` actor, GLES2-compatible rendering and no mandatory native plugins.
The mission setup, `approach`, `padding` and `--compact` passes below are
specific to Cruelty Squad.

### Find the player from inputs alone

For games that boot straight into play you can skip the hand-written recipe:

```sh
python3 scripts/slices/discover.py first.pck second.pck .cache/walk.json
python3 scripts/slices/compile.py .cache/walk --recipe .cache/walk.json
```

Discovery runs each game twice from a fresh start, observes an idle period,
then holds W in one run and S in the other. It looks for exactly one 3D
kinematic or rigid body with a stable start and opposing horizontal motions.
This distinguishes the player from falling objects, lifts and moving NPCs.
The recipe places a checkpoint three quarters of the way along the dominant
forward axis. The compiler still has to reach it on both builds.

The two demo packs above work with filenames `a.pck` and `b.pck` and no
scene, node or checkpoint hints. The output is a starting point for editing,
not an inferred mission objective. Blocked starts, other controls or multiple
bodies moving together can prevent discovery. In those cases, choose the
scene and actor explicitly.

If the first screen has buttons but no bodies, discovery lists the enabled,
visible Godot buttons and stops. Choose one by its node path. For example,
the `3d/truck_town` demo starts at a vehicle selector:

```sh
python3 scripts/slices/discover.py truck-town.pck second.pck .cache/drive.json --first-button MiniVan
python3 scripts/slices/compile.py .cache/drive --recipe .cache/drive.json
```

Use `--second-button` for the other game. The recipe stores the selection
as `button`. On every launch the observer opens the main scene and emits
that button's `pressed` signal once, so the game's own setup runs. In Truck
Town this creates the town alongside the menu. Discovery follows the vehicle
outside the menu's subtree and derives a driving checkpoint. This handles a
single Godot button, not multi-step menus or custom controls.

### Profile Cruelty Squad by hand

To record Cruelty Squad's first mission, run:

```sh
PACK='/path/to/Cruelty Squad/crueltysquad.pck'
TRACE=1 bash scripts/prepare-cruelty-squad.sh "$PACK" .cache/profile Level1
go run . -addr 127.0.0.1:8081 -dir .cache/profile
```

Open the local server in Chrome, play the scene, then use DevTools
`copy(JSON.stringify(packTrace()))` and paste into `.cache/run.json`.
The profile launcher records unique Godot seek offsets, the live scene name
and the source pack's SHA-256. `sceneState` reports physics ticks, player
position and health from the game. Stop this server before testing the slice.

```sh
OUT=.cache/slices/cruelty
mkdir -p "$OUT"
python3 scripts/slices/godot.py "$PACK" "$OUT/godot.pck" .cache/run.json \
  --boundary 'res://Levels/*.tscn' --boundary 'res://Cutscenes/*.tscn'
bash scripts/prepare-cruelty-squad.sh "$OUT/godot.pck" "$OUT" Level1
go run . -addr 127.0.0.1:8082 -dir "$OUT"
```

Pass additional trace files after the first to combine playthroughs of the
same scene. The extractor matches seeks to PCK directory offsets, then follows
literal `res://` references, including `.import` and `.remap` indirection.
The game manager lists the whole campaign. The two boundary globs keep only
observed scenes in those branches, without cutting off dependencies elsewhere.
`godot.pck.json` lists retained resources: `via: null` means an observed offset;
other entries name the first parent that brought them in. The new PCK has
its own directory and checksummed payloads. It doesn't fetch missing entries.

### Trim mission preloads

Install `fonttools==4.69.1` in the Python environment and add `--compact`
to `compile.py` or `godot.py` for Cruelty Squad. Direct launches look up
the mission in `Global.LEVEL_META` so they don't play the headquarters
soundtrack. The observer records Vorbis streams assigned to 2D mixer
channels. The writer keeps the union across traces, plus songs referenced
outside the manager. Instead of deleting the other preloads and breaking
script initialization, it supplies a marked, silent sample. Assigning one
of those samples fails the comparison and stops the player. Record a longer
trace or turn off `--compact` for routes that trigger different music.

This mode also subsets the ExtB font to the Basic Multilingual Plane. Skip
it if you need supplementary characters. The compiler compares mission and
stream paths, not decoded waveforms or all possible UI text.

### Cut a smaller region inside a Qodot scene

Add `"padding": 20` to a scene in a recipe, or pass `--padding 20` to
`godot.py` with a fresh trace. The observed player bounds plus 20 world
units on each side define the area for local interactions. Without this
option, the writer keeps the selected map intact.

The profile also casts rays from the camera in all directions, even behind
the player. It samples every four units of travel or 90 physics ticks,
using 96 bearings and 12 slopes. The trace stores the eight-unit grid
cells hit by those rays. Outside the local box, the writer keeps those
cells and one layer of neighbors. This retains distant scenery on an open
street without requiring the same large margin inside a courtyard. Older
traces without `sight` use the box alone.

The cut preserves whole intersecting triangles and brushes, compacts vertex
and navigation indices and culls distant instanced entities. It leaves the
player, objective actors, global scripts and non-worldspawn meshes alone.
`region.counts` in the report gives `[original, retained]` for these sets.
In one courtyard trace, the slice kept 3,964 of 10,520 world triangles
and 358 of 896 collision brushes. The player still opened the patterned
door and walked inside.

This pass expects the identity transforms and specific packed ArrayMesh
format of these Qodot exports. Collision rays can miss transparent surfaces,
thin objects or views through doors that weren't opened. Inspect both
views and play past the checkpoint before choosing a margin. Distant scenery,
off-route AI and navigation outside the box can change. The box itself isn't
a physical wall; use the uncut version for unrestricted exploration.

This is a conservative scene slice, not proof of minimality. Preloaded data
counts as touched even if never displayed. Compressed references and computed
paths can escape the scan. Check `sceneState` and the console while trying
different routes in the output. Transitions to omitted maps aren't supported.
The pack reader targets standalone format-1 Godot 3 exports. The Steam shim
and mission observer are specific to this game build.

## Deus Ex: observe UE1 exports and pack only retained byte ranges

Build the pinned [deus_ex_web](https://github.com/Rydgel/deus_ex_web) browser
runtime with Node 22.12+, npm and rustup. Choose a map by its exact basename
without `.dx`. The profiling directory links to the source data. Never serve
it publicly.

```sh
bash scripts/build-deus-ex.sh
GAME='/path/to/Deus Ex'
MAP=01_NYC_UNATCOIsland
node scripts/slices/deus.mjs "$GAME" "$MAP" .cache/island-profile
go run . -addr 127.0.0.1:8081 -dir .cache/island-profile
```

Play through the area. In Chrome DevTools, verify
`deusExViewer.status().mode === 'play'` (Inspect mode is just a map viewer).
Save `copy(JSON.stringify(packageTrace()))` as `.cache/island.json`. Stop
the profiling server. Use a fresh destination for each build:

```sh
node scripts/slices/deus.mjs "$GAME" "$MAP" .cache/island .cache/island.json
go run . -addr 127.0.0.1:8082 -dir .cache/island
node --test scripts/slices/*.test.mjs
```

The reader records file opens and zero-based export indices when the runtime
looks up an object's serialized offset. It captures both rendering and
simulation by running them in the same browser frame. The engine patch also
skips the Training diagnostic catalog if its map isn't installed. Without
that change the runtime silently falls back to Inspect on Liberty Island.
The generated site includes the engine's AGPL license, original source
archive, patch and build command. DLL names participate in package lookup;
the build never reads their contents.

`scene.json` records each retained file's source hash and original byte
ranges. The slicer keeps one map, the package tables, executable script
objects, observed exports, direct map imports in those packages and some
families that vary across runs, such as player sounds. It removes unobserved
media payloads and unused packages. The reader expands the ranges at their
original addresses in memory, because UE1 embeds offsets inside objects.
This reduces download size, not peak memory. The denominator counts eligible
game files, excluding the engine, native binaries, saves and manuals.

Try a different route. Inspect `packageTrace().misses`, `deusExViewer.status()`
and the console. Pass multiple traces to merge coverage, including a trace
of the failing slice to add missed exports. For a missing whole package,
record that path on the original profile. A clean trace covers the tested
route only. The browser runtime is an independent implementation; it does
not guarantee desktop fidelity.

### Start at a saved moment instead of the map entrance

Rebuild the patched engine first. In a standalone Deus Ex profile, play up
to the moment, then run `downloadMoment()` in the browser console. This uses
the runtime's `SaveCurrentLevel` with the player included. It downloads one
`.dxs` containing the world, not a browser save slot, video or input replay.
Treat the file as private game data. No `SaveInfo.dxs` is needed.

Add `"moment": "00_Training.dxs"` to the corresponding scene in a private
recipe, relative to the recipe file. Pass that recipe to `compile.py`. Set
a checkpoint ahead of the new starting point. To build manually, pass
`--save path/to/00_Training.dxs` to **both** invocations of `deus.mjs` above.
Always trace the saved world itself: it numbers objects differently. The
writer verifies the map name and player, and replaces the original `.dx`
entirely. The client loads `data/Save/<map>.dxs` through the engine's
saved-level path. The original installation is not consulted at playback.

In Training, saving after opening the first door restored the player beside
the open door and allowed walking through without using it again. On Liberty
Island a save partway along the pier restored the player away from the start.
The engine advances during warm-up. Transient messages and conversations
can disappear, and a restored mover can be passable without the fresh map's
diagnostic animation state. Verify the actual interaction you want to keep.
