# From a Linux executable to a playable moment

The input is a pair of **stripped Linux binaries**, Debian's Chocolate
Doom 3.1.0-1 running Freedoom 0.13.0-2 and SDL Sopwith 2.8.0-1. The output
is a static site with two collages. The browser gets translated code and a
small memory image for each scene. It never boots Linux, runs a CPU emulator,
downloads the level pack or replays inputs to get to the starting frame.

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
.cache/lifter/bin/python -B scripts/native/build.py --linux .cache/linux-amd64 .cache/cuts
python3 -m http.server 8080 --bind 127.0.0.1 --directory .cache/cuts/site
```

Alternatively, run the same recipe on **RISC-V** builds with QEMU 10:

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
only the recorder. Game source downloads are for attribution and the
optional **Source & licenses** archive, never inputs to the translation.

Open `http://127.0.0.1:8080/` in a current desktop Chromium browser.
The scene waits for your first game key. Hold **W** then **B** in Crossfire,
or **H** then **W** in Free fall. Checkpoints watch world coordinates, score
and the pilot's return to base. They're independent of the keyboard handler.
Use **F1** to switch manually, **P** to pause or **R** to retry one scene.

**M** saves the current frame as a self-contained HTML file. Open that file
directly, even offline, and play or cut again. Each file holds one scene,
including its WebAssembly, live memory, registers, clock, key state and
allocator cursor. It inherits the original cut's limits. Moving the start
forward doesn't discover new dependencies or shrink the slice again.

## What the compiler observes

1. `record.py` launches the unmodified executable natively on x86-64 or
   under QEMU user mode on RV64 for each input branch. An SDL interposer supplies deterministic time and
   keyboard events. At the chosen `SDL_RenderPresent`, `present.S` captures
   the return PC and the registers that must survive a call. `capture.c`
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
5. The final comparison uses the original executable's recorded outputs,
   including two branches per scene excluded from profiling and repair.
   It checks every frame's exact SDL texture bytes, the selected game objects
   and the clock. It starts a fresh instance from a new cut twice per branch
   to test the same restore path as an offline file. Only after verification
   does `compose.mjs` pack and deduplicate the playable files.

## Inspect or change a cut

Edit a copy of `scripts/native/scenes.json` and pass `--recipe FILE` to
`build.py`. Each `[count, keys]` holds a chord for that many presented
frames, not milliseconds. `""` is idle, `" "` is Space. `approach` ends at
the first playable frame. `train` and `test` begin **after** it. The browser
gets the state at that frame, not the approach. `keys` maps controls to SDL
scancodes. J/L also accept the left/right arrows.

Telemetry is recipe-specific. `observe` names data symbols or
`[symbol, byteOffset, byteCount, kind]` ranges. Use `"object"` for fields
inside the named object or `"pointer"` to dereference the symbol first.
The x86-64 examples use matching Debian debug packages to locate these
fields. They exclude address-dependent links from the comparison. `metric`
selects a signed 32-bit value by `[observation, byteOffset, optionalScale]`.
`target` is the checkpoint, `action` drives the browser test and `playing`
reads zero at the end of a run. These offsets belong to the pinned binaries.
The translator itself uses no game symbols to identify gameplay functions.

```sh
python3 -B -m unittest discover -s scripts/native
node scripts/native/check.mjs .cache/cuts/scenes/concourse .cache/cuts/private/concourse
# With agent-browser and the site running:
bash scripts/slices/check.sh http://127.0.0.1:8080
```

`scenes/ID/scene.json` records the input binary digest, cut frame, block
counts and page counts. `private/ID/` contains the full profile build,
reference digests, coverage and the repaired routes, if any. The browser
test plays through each checkpoint and checks input release, clock freezing
and repeated switching without reloading the scenes.

## Scope and safety

Use only trusted programs, packages and recipes. Both capture paths run
native programs without a sandbox. Serve **only `site/`**. Process memory can contain unrelated data,
including in a retained page. Inspect any new title before sharing a build.
The source download includes the recipe and build scripts. Generated sites
and saved HTML contain game code and data. Preserve the license notices and
provide corresponding source if redistributing GPL-covered games.

The tested path is single-threaded x86-64 or RV64 Linux, a subset of each
instruction set and library ABI, keyboard input, software rendering to a full 32-bit SDL2
texture and no audio. The two original games still run their own simulation
and renderer. This doesn't handle arbitrary Linux binaries, Windows,
game code in shared libraries, GPU commands, late file reads or networking.
The cut is a conservative approximation. An unseen input can still require
an omitted page, indirect target or library call. The player stops that
scene and lets you retry instead of silently reading zero-filled memory.
