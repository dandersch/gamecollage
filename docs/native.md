# From a Linux executable to a playable moment

The compiler takes **stripped Linux executables** and a recipe for reaching
a moment in each game. It produces a static site and a single offline HTML
file with the same collages. The browser starts at the cut with translated
game code and a slice of live memory. It never boots Linux, runs a CPU
emulator, downloads the level pack or replays inputs to reach that frame.

| Recipe in `scripts/native/` | Debian games | Target |
| --- | --- | --- |
| `threads.json` | Simutrans 124.3-2 with pak64 121.0-1 and Neverball | x86-64, pthread barriers, mutexes and conditions, RGB565 and WebGL 2 |
| `shaders.json` | OpenMRac 1.2-3 with Neverball and Neverputt | x86-64, GLSL 330 core to WebGL 2, OpenAL to Web Audio |
| `opengl.json` | Neverball and Neverputt 1.6.0+git20180603-3+b1 | x86-64, OpenGL to WebGL 2, sound effects |
| `scenes.json` (default) | Chocolate Doom 3.1.0-1 with Freedoom 0.13.0-2, SDL Sopwith 2.8.0-1 | x86-64 or RV64, software SDL2 frames, silent |

## Build and play

Tested on Debian 13 x86-64 with Python 3.13, Node 26, WABT 1.0.36
and ImageMagick 7 (`magick`). Use Node 22.12 or newer with Wasm tail calls.
Use a new output directory. On one CPU the build takes several minutes.
For the **x86-64 desktop** builds:

```sh
sudo apt-get install gcc libc6-dev binutils wabt debian-archive-keyring \
  ca-certificates python3 python3-venv imagemagick
python3 -m venv .cache/lifter
.cache/lifter/bin/pip install iced-x86==1.21.0
bash scripts/native/fetch.sh .cache/linux-amd64 amd64
.cache/lifter/bin/python -B scripts/native/build.py --linux .cache/linux-amd64 \
  --recipe scripts/native/shaders.json .cache/cuts
python3 -m http.server 8080 --bind 127.0.0.1 --directory .cache/cuts/site
```

Use `--recipe scripts/native/threads.json` to try cooperative workers,
`--recipe scripts/native/opengl.json` for just the ball games or omit
`--recipe` for the software examples. In a downloaded **Source & licenses**
archive the selected recipe is already `scenes.json`, so omit that option
there too.

Add `--gpu` with `libgl-dev` and `libegl-dev` installed to bind an
independent OpenGL frame capture to live WebAssembly draws. See the
[mixed collection](slicing.md#play-with-reconstructed-graphics) for the
tested Speedway and Bank turn recipe and the Unity pairing.

Alternatively, run the software examples on **RISC-V** builds with QEMU 10:

```sh
sudo apt-get install gcc-riscv64-linux-gnu libc6-dev-riscv64-cross \
  binutils-riscv64-linux-gnu qemu-user wabt debian-archive-keyring \
  ca-certificates python3 imagemagick
bash scripts/native/fetch.sh .cache/linux
python3 -B scripts/native/build.py .cache/cuts
python3 -m http.server 8080 --bind 127.0.0.1 --directory .cache/cuts/site
```

Run everything after `apt-get` as an ordinary user. The fetch script uses a
separate apt cache, verifies Debian's signed package index and unpacks the
target packages without installing them on the host. The C compiler builds
the recorder and a font helper. The game sources go into the optional
download archive. The translator never reads or builds them. OpenGL capture
uses offscreen Mesa on the CPU. The recorder disables the SDL audio thread
in the ball games, so a message about failing to open the audio device is
expected there. OpenMRac uses OpenAL Soft's loopback device instead.

Open `http://127.0.0.1:8080/` in a current desktop Chromium browser. For
offline play, choose **Save collection offline** or open the generated
`site/collection.html` directly. That file includes all the selected scenes,
controls and license notices. Each scene waits for your first game input.
Checkpoints read the running game's state independently of the keyboard.

| Collage | First scene | Second scene |
| --- | --- | --- |
| Land and roll | Click five open patches of grass in the lower right of Simutrans | Hold **W** to collect a coin in Neverball |
| Rolling start | Hold **W** to reach the bend in OpenMRac | Hold **W** to collect a coin in Neverball |
| Cut the corner | Press **Space** to putt down the ramp | Hold **W + A** to turn left in OpenMRac |
| On the money | Hold **W** to collect a coin | Press **Space** to putt toward the flag |
| Downhill | Press **Space** to roll down the ramp | Hold **W** to cross the coin field |
| Crossfire | Hold **W** to cross the hall | Hold **B** to score 100 points |
| Free fall | Hold **H** to land | Hold **W** to advance |

Use **F1** to switch manually, **P** to pause or **R** to retry one scene.
Turn off automatic switching to drive a full lap. In OpenMRac, **W**
accelerates, **A/D** steer and **S** brakes or reverses.
For a different shot in Neverputt, aim with **A/D** and set power with
**W/S** before pressing **Space**.

**M** saves the current frame as a self-contained HTML file. Open that file
directly, even offline, and play or cut again. Each file holds one scene,
including its WebAssembly, memory, registers, clock, key state and allocator.
The 3D games also save their current graphics state and the playback position
of live effects. Moving the start forward doesn't discover new dependencies
or shrink the slice again.

## What the compiler observes

1. `record.py` launches the unmodified executable natively on x86-64 or
   under QEMU user mode on RV64 for each input branch. An SDL interposer
   supplies deterministic time and keyboard events. At `SDL_RenderPresent`
   or `SDL_GL_SwapWindow`, `present.S` captures the return PC and the
   registers that must survive a call. `capture.c`
   snapshots readable mappings, omitting other libraries' executable pages
   and the initial process environment. On x86-64 the snapshot preserves
   the original randomized 64-bit pointers. Wasm translates an address only
   when dereferencing it, packing distant mappings into 384 MiB of linear
   memory. The RV64 process runs directly within that range.
2. `lift.py` and the selected backend (`amd64.py` or `rv64.py`) read the
   main executable's instructions, relocations, imports, unwind ranges
   and jump tables. They translate basic blocks into Wasm
   functions. Direct branches become tail calls. Indirect calls and returns
   use a table. Present returns to the host with the PC ready to continue.
   Only the game binary is translated. `runtime.mjs` supplies the required
   library calls, input, virtual clock and pixel format conversion.
3. The first translation marks executed blocks and accessed 4 KiB pages on
   training inputs. Host reads count too. `build.py` keeps both sides of
   reachable branches, direct calls, inferred callbacks and switch targets.
   If every path through a callee ends in an unavailable host call, the
   compiler can drop its return edge. It keeps the call and its diagnostic.
   An unobserved branch or unresolved jump alone never justifies pruning.
   It keeps touched memory and one adjacent page on each side within the
   same mapping. On touched pages it also looks for short lists of pointers
   with matching start, end, capacity and element count. An unvisited cell of
   a track can have its own list of objects the car has already encountered.
   The compiler keeps the list only if its capacity fits in 4 KiB and every
   entry points back into the original retained pages of the same mapping.
   It never searches those newly retained pages for more links. The recorder
   isolates each copied driver resource in its own mapping, so reading one
   shader doesn't retain the next. The compiler clears the original `.text`
   bytes from the packed pages.
4. `check.mjs` tests the smaller build with idle input and each held key
   for up to 90 simulated seconds, plus 32 deterministic 15-second chords
   per scene. Pointer scenes keep the long idle test but use four-second
   sequences of taps and clicks instead of held keys and chords.
   When a path fails, it replays the whole path against the full
   translation and adds the missing coverage. A second miss after rebuilding,
   or a failure in the full translation, fails the build. These probes check
   for missing dependencies. They are **not** native equivalence tests.
5. The final comparison uses the original executable's recorded outputs.
   The examples reserve at least two branches per scene for this check.
   It checks selected game objects and the clock on every frame, plus exact
   SDL texture bytes or the ordered OpenGL draw signatures (mode, offset,
   count, type and bound object IDs). OpenMRac also checks the program,
   vertex array and texture units at each draw. The trace includes each
   shader uniform write in order, with the exact float bits of vectors and
   matrices. The same draws can otherwise hide a wrong camera transform.
   The compiler also checks the order and parameters of OpenAL commands.
   It restores a fresh instance from a new cut twice per branch. Only then
   does `compose.mjs` pack the site.

## Cooperative workers

**Land and roll** opens a pak64 save with Simutrans' raise-land tool
selected. Tap **WASD** or the arrow keys to pan. Press **X** to dismiss a
message. The checkpoint reads the sum of the 65 × 65 signed corner heights.
Raising a slope can move several corners. A rejected edit doesn't count.
The menu bar and status strip are outside the playable area.

The recipe enables **Smart hide objects** through the game's display menu.
Click the factory near the center and dismiss the terrain warning with **X**
to see through it. The drawing thread covering the cursor asks the other
threads to pause. They report in on one condition variable and sleep on
another, sharing a mutex. The requester can now temporarily change the
global drawing settings, draw the tile, restore the settings and wake its
peers. All of this runs in the translated game code.

The stock Linux process runs with `-threads 3`. It has two rendering
workers and two world workers in addition to the main thread. At present,
`threads.c` waits for all four workers to park at `pthread_barrier_wait`.
It records each barrier's address and participant count, plus each worker's
return address, stack pointer, callee-saved registers and thread-local base.
The main snapshot contains their stacks, the heap and the framebuffer.

Callgrind traces only the training routes after the cut. The first lift
includes whole functions containing observed instructions and one hop of
direct callees. The native comparisons use separate runs without Callgrind.
Each frame checks the number of barrier releases, terrain grid, camera
fields, paused-worker count, Smart Hide flag, clock and exact converted SDL
pixels. The build also reports condition waits and contended acquisitions
in Wasm. Their counts depend on scheduling and can differ from Linux.

The browser runs **one** Wasm instance on one host thread. The scheduler
saves the guest registers at a barrier, busy mutex or condition wait and
runs the next ready thread. The main thread and both drawing workers meet
at two barriers per frame. The world pool stays parked. Uncontended locks
continue in Wasm without a context switch.

`pthread_cond_wait` queues the caller and releases its mutex in one step.
Signal moves one existing waiter and broadcast moves all of them to the
mutex queue. Only the owner can resume. Unlock hands ownership to the
oldest waiter, even if the unlocker immediately tries to lock again.

Other fixed pools can be asleep in `pthread_cond_wait` at the cut. The
recorder tracks direct calls from the executable, excluding SDL's internal
waits. Offline saves preserve the worker continuations, condition queues
and associated mutexes. Choose a frame boundary where all jobs have
finished and no wakeups or held locks carry over. Playback stops if the
main thread cannot reach present or a mutex remains held after parking.
There is no parallel speedup, preemption, thread creation after the cut,
recursive locking or timed wait support.

## Where the 3D engine ends

**OpenMRac** runs its own car physics, camera, HUD and rendering decisions
in Wasm. At the cut, `gpu.c` reads back the linked programs' attached
vertex and fragment sources, attribute slots, uniforms, vertex array,
buffers, 2D textures and cube maps. They use the same memory profiler as
the CPU. `gl.mjs` links each program on first use. It replaces the desktop
version directive with GLSL ES 300 and high precision defaults, binds the
original attribute slots and resolves uniform locations by name. This
requires shaders whose bodies already fit the WebGL 2 language subset.

For example, both races start with nine linked programs. Speedway keeps
shader source for seven of them and Factory bend keeps eight. The program
table in `scene.json` still describes all nine handles. Only the retained
programs have source bytes in `data/state.bin`.

`openal.c` advances the native mixer on the game clock and captures mono
PCM buffers, source bindings, gain, pitch, loop flags and playback offsets.
`openal.mjs` turns live sources into Web Audio nodes. It tracks changes in
pitch so a save made mid-acceleration can resume partway through the loop.
The tests compare commands, not the final sound wave. The native lap test
uses a fresh home directory per route so a saved ghost cannot affect the
next race. In the browser, replay writes advance a file position and discard
the bytes. They never write a ghost to disk.

Neverball and Neverputt are different executables that share an engine.
Their translated code still handles physics, camera movement, gameplay
and draw calls. `gpu.c` reads textures and vertex/index buffers back from
the desktop driver at the cut. It gives each resource page-aligned storage
so the same profiler can discard data the scene never draws. `gl.mjs` maps
the fixed-function subset to shaders, buffers and texture uploads in WebGL 2.
It also handles geometry and textures that change after the cut.

With `--gpu`, a separate process stops at the cut without receiving any
future input. The build compares its pixels to the CPU checkpoint, verifies
the shader and base texture bytes against the sliced memory, then adds
the captured mip levels and vertex streams. These take 1,552,384 extra
bytes on Speedway and 516,096 on Bank turn before compression. They share
the space below the label cache with the runtime heap.

The player reconstructs those resources once per restore. It matches each
static draw by program, primitive, rebased indices, attribute layout and
actual vertex bytes. It caches the result until a buffer changes. Newly
visible meshes, rewritten buffers and client arrays use the live buffer
path. Both paths take uniforms, constants and draw order from the game.
This binding expects stable program and texture names between launches
and a default window framebuffer. `verify-gl.mjs` also checks that each
branch actually draws with reconstructed vertex arrays.

When a new input path needs a label, the full translation can ask SDL_ttf
to render it at build time. The slice carries the resulting surfaces. For
sound, `effects.function` names a `void (const char *, float)` engine call
to replace. Profiling and repair discover the Ogg files requested under
`effects.root`. The browser decodes only those files and plays them at the
requested gain. This replaces the native mixer. It doesn't reproduce its
PCM output or background music.

Matching commands doesn't prove that pixels match. `verify-gl.mjs` plays
the same branches in Chromium. It checks the clock, observed game state,
graphics submissions and any OpenAL commands on **every frame**, then
compares the **final image of each branch** against Mesa. To allow for
rasterization and filtering differences, the mean absolute error may reach
1 per RGB channel out of 255. This check catches a lighting error in which
the texture darkens the highlights on the rails even though the game submits
the right draws.

## Inspect or change a cut

Edit a copy of a recipe and pass `--recipe FILE` to
`build.py`. Each `[count, keys]` holds a chord for that many presented
frames, not milliseconds. `""` is idle, `" "` is Space. `approach` ends at
the first playable frame. The browser gets the state at that frame, not the
approach. `keys` maps controls to SDL scancodes. Arrow keys also work for
controls mapped to those scancodes. A nested plan repeats a sequence:
`[3, [[1,"W"],[2,""]]]` taps W three times. With at most 30 keys,
`[1,{"text":"u"}]` types one ASCII character and `[1,{"click":[408,360]}]`
clicks a pixel. Set `pointer` to `[left,top,right,bottom]` in framebuffer
coordinates, excluding the right and bottom edges, to accept browser clicks.

`{"id":"bank-turn","from":"opengl.json"}` imports that scene and its
game definition from a recipe relative to this one. The build writes the
resolved recipe to `recipe.json` and includes it in the source download.
A scene's `settings` replace the game's defaults, for example to choose a
different car and track before running the same menu inputs.

`train` and `test` begin **after** the cut. Each scene inherits both lists
from its game and can append routes of its own. For example, **The ramp**
trains on a second shot and a hole in one, then checks a different shot
against the native executable without adding its dependencies to the slice.

If a scene on the hosted site stops with **Outside this cut**, run this in
the collection's browser console before retrying:

```js
JSON.stringify(Collage.snapshot().games.find(game => game.miss).repro)
```

Append that route to the scene's `train` list and rebuild. If the full
translation fails too, the missing instruction or library call needs an
implementation. The player keeps only game controls and frame counts in
memory, resets them on retry and never sends them to the server. Neither
the offline collection nor individual saved moments record routes.

Telemetry is recipe-specific. `observe` names data symbols or
`[symbol, byteOffset, byteCount, kind]` ranges. Use `"object"` for fields
inside the named object or `"pointer"` to dereference the symbol first.
`"memberPointer"` also dereferences the pointer at the field offset.
The x86-64 examples with named observations use matching Debian debug
packages to locate these fields and the optional sound hook.

**OpenMRac needs no debug package.** Its observation is
`{"name":"car","stackPointer":8304,"offset":8,"size":60}`. At frame
presentation, read the pointer 8,304 bytes above the caller's stack pointer,
skip the first eight bytes and compare the next 60 bytes. This avoids
address-dependent links and works across randomized process addresses.
The slot and field layout are specific to this executable.

`metric` selects `[observation, byteOffset, scale, type]`.
The scale defaults to 1 and the type to signed 32-bit integer. Use `"f32"`
for a float or `"sum-i8"` to sum signed bytes from the offset to the end.
`target` sets the checkpoint and `action` or a multi-step `route` drives the
browser test. A run ends when `playing` reaches zero or `ended` becomes nonzero.
These symbols and offsets belong to the pinned binaries. The block decoder
doesn't need the game's debug symbols.

```sh
python3 -B -m unittest discover -s scripts/native
node scripts/native/check.mjs .cache/cuts/scenes/bank-turn .cache/cuts/private/bank-turn
# With agent-browser and the site running:
bash scripts/slices/check.sh http://127.0.0.1:8080
# With networking disabled in Chromium:
bash scripts/slices/check.sh "file://$PWD/.cache/cuts/site/collection.html"
# Either 3D recipe:
node scripts/native/verify-gl.mjs .cache/cuts http://127.0.0.1:8080/
```

`scenes/ID/scene.json` records the input binary digest, cut frame, block
counts and page counts. `private/ID/` contains the full profile build,
reference digests, coverage and the repaired routes, if any. The browser
test plays through each checkpoint and checks input release, clock freezing
and repeated switching without reloading the scenes.

## Scope and safety

Use only trusted programs, packages and recipes. Both capture paths run
native programs without a sandbox. Serve **only `site/`**. Process memory can
contain unrelated data, even in a retained page. Inspect any new title before sharing a build.
The source download includes the recipe, build scripts and Debian sources
for the selected games. Generated sites and saved HTML contain game code and
data. OpenMRac uses BSD-2-Clause for the game and CC0 for the data. Preserve
the notices and provide corresponding source for GPL-covered games.

The tested path covers single-threaded play or the fixed workers above, a
subset of each Linux instruction set and library ABI, keyboard and click
input and either a full RGB565 or 32-bit SDL2 texture or the OpenGL subset
above. It doesn't handle Windows,
game logic in shared libraries, arbitrary shaders, multiple render targets,
streaming or spatial audio, general file reads or networking. Each new
engine can require new instructions or host calls.
An unseen input can still require a missing page, indirect target, label or
library call. The player stops that scene and lets you retry. An unavailable
sound effect is skipped with a warning.
