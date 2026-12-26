# From a Linux executable to a playable moment

The compiler takes **stripped Linux executables** and a recipe for reaching
a moment in each game. It produces a static site and a single offline HTML
file with the same collages. The browser starts at the cut with translated
game code and a slice of live memory. It never boots Linux, runs a CPU
emulator, downloads the level pack or replays inputs to reach that frame.

| Recipe in `scripts/native/` | Debian games | Target |
| --- | --- | --- |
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
  --recipe scripts/native/opengl.json .cache/cuts
python3 -m http.server 8080 --bind 127.0.0.1 --directory .cache/cuts/site
```

Omit `--recipe scripts/native/opengl.json` for the software examples. In a
downloaded **Source & licenses** archive the selected recipe is already
`scenes.json`, so omit that option there too.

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
uses offscreen Mesa on the CPU and deliberately disables the original audio
thread. A message about failing to open the audio device is expected.

Open `http://127.0.0.1:8080/` in a current desktop Chromium browser. For
offline play, choose **Save collection offline** or open the generated
`site/collection.html` directly. That file includes both collages, their
controls and license notices. Each scene waits for your first game key.
Checkpoints read the running game's state independently of the keyboard.

| Collage | First scene | Second scene |
| --- | --- | --- |
| On the money | Hold **W** to collect a coin | Press **Space** to putt toward the flag |
| Downhill | Press **Space** to roll down the ramp | Hold **W** to cross the coin field |
| Crossfire | Hold **W** to cross the hall | Hold **B** to score 100 points |
| Free fall | Hold **H** to land | Hold **W** to advance |

Use **F1** to switch manually, **P** to pause or **R** to retry one scene.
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
   It keeps touched memory and one adjacent page on each side within the
   same mapping. It clears the original `.text` bytes from those pages.
4. `check.mjs` tests the smaller build with idle input and each held key
   for up to 90 simulated seconds, plus 32 deterministic 15-second chords
   per scene. When a path fails, it replays the whole path against the full
   translation and adds the missing coverage. A second miss after rebuilding,
   or a failure in the full translation, fails the build. These probes check
   for missing dependencies. They are **not** native equivalence tests.
5. The final comparison uses the original executable's recorded outputs.
   The examples reserve at least two branches per scene for this check.
   It checks selected game objects and the clock on every frame, plus exact
   SDL texture bytes or the ordered OpenGL draw signatures (mode, offset,
   count, type and bound object IDs). It restores a fresh instance from a
   new cut twice per branch. Only then does `compose.mjs` pack the site.

## Where the 3D engine ends

Neverball and Neverputt are different executables that share an engine.
Their translated code still handles physics, camera movement, gameplay
and draw calls. `gpu.c` reads textures and vertex/index buffers back from
the desktop driver at the cut. It gives each resource page-aligned storage
so the same profiler can discard data the scene never draws. `gl.mjs` maps
the fixed-function subset to shaders, buffers and texture uploads in WebGL 2.
It also handles geometry and textures that change after the cut.

When a new input path needs a label, the full translation can ask SDL_ttf
to render it at build time. The slice carries the resulting surfaces. For
sound, `effects.function` names a `void (const char *, float)` engine call
to replace. Profiling and repair discover the Ogg files requested under
`effects.root`. The browser decodes only those files and plays them at the
requested gain. This replaces the native mixer. It doesn't reproduce its
PCM output or background music.

Matching draw signatures doesn't prove that pixels match. `verify-gl.mjs`
plays the same branches in Chromium and compares the **final image of each
branch** against Mesa. It allows a mean absolute difference of 1 per RGB
channel out of 255 for rasterization and filtering differences. This check
catches a lighting error in which the texture darkens the highlights on
the rails even though the game submits the right draws.

## Inspect or change a cut

Edit a copy of either recipe and pass `--recipe FILE` to
`build.py`. Each `[count, keys]` holds a chord for that many presented
frames, not milliseconds. `""` is idle, `" "` is Space. `approach` ends at
the first playable frame. The browser gets the state at that frame, not the
approach. `keys` maps controls to SDL scancodes. Arrow keys also work for
controls mapped to those scancodes.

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
The x86-64 recipes use matching Debian debug packages to locate these
fields and the optional sound hook. They exclude address-dependent links
from comparisons. `metric` selects `[observation, byteOffset, scale, type]`.
The scale defaults to 1 and the type to signed 32-bit integer. Use `"f32"`
for a float. `target` sets the checkpoint and `action` drives the browser
test. A run ends when `playing` reaches zero or `ended` becomes nonzero.
These symbols and offsets belong to the pinned binaries. The block decoder
doesn't need the game's debug symbols.

```sh
python3 -B -m unittest discover -s scripts/native
node scripts/native/check.mjs .cache/cuts/scenes/bank-turn .cache/cuts/private/bank-turn
# With agent-browser and the site running:
bash scripts/slices/check.sh http://127.0.0.1:8080
# With networking disabled in Chromium:
bash scripts/slices/check.sh "file://$PWD/.cache/cuts/site/collection.html"
# OpenGL recipe only:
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
The source download includes the recipe and build scripts. Generated sites
and saved HTML contain game code and data. Preserve the license notices and
provide corresponding source if redistributing GPL-covered games.

The tested path covers a single gameplay thread, a subset of each Linux
instruction set and library ABI, keyboard input and either a full 32-bit
SDL2 texture or the OpenGL subset above. It doesn't handle Windows,
game logic in shared libraries, arbitrary shaders, general file reads or
networking. Each new engine can require new instructions or host calls.
An unseen input can still require a missing page, indirect target, label or
library call. The player stops that scene and lets you retry. An unavailable
sound effect is skipped with a warning.
