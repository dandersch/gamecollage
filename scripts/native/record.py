"""Capture a private process image and independent continuations on Linux."""

from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
import struct
import subprocess


HERE = Path(__file__).resolve().parent
MEMORY_MB = 384


def build_recorder(root, output, arch, gl=False, openal=False, threads=False):
    include = root / 'usr/include'
    target = {'riscv64': 'riscv64-linux-gnu', 'amd64': 'x86_64-linux-gnu'}[arch]
    cc = [target + '-gcc', '-O2', '-Wall', '-Wextra', '-I', include, '-I', include / target]
    hooks = []
    libs = root / 'usr/lib' / target
    if (gl or openal or threads) and arch != 'amd64':
        raise ValueError('OpenGL, OpenAL and worker capture require x86-64')
    if threads:
        hooks.extend(['-DCAPTURE_THREADS', HERE / 'threads.c'])
    if gl:
        hooks.extend(['-DCAPTURE_GL', HERE / 'gpu.c', '-L', libs, '-l:libGL.so.1'])
        subprocess.run([*cc, HERE / 'label.c', '-L', libs, f'-Wl,--disable-new-dtags,-rpath,{libs}',
                        f'-Wl,--dynamic-linker,{libs}/ld-linux-x86-64.so.2', '-l:libSDL2-2.0.so.0',
                        '-l:libSDL2_ttf-2.0.so.0', '-o', output.with_name('label')], check=True)
    if openal:
        hooks.extend(['-DCAPTURE_AL', HERE / 'openal.c', '-L', libs, '-l:libopenal.so.1'])
    subprocess.run([*cc, '-shared', '-fPIC', HERE / 'capture.c',
                    HERE / 'present.S', *hooks, '-o', output], check=True)


def symbols(root, binary):
    # Recipes can name data to observe and engine calls to replace. The
    # block decoder itself doesn't need symbol names or debug information.
    notes = subprocess.check_output(['readelf', '-n', binary], text=True)
    build = re.search(r'Build ID: (\w+)', notes)
    debug = root / 'usr/lib/debug/.build-id' / build[1][:2] / (build[1][2:] + '.debug') if build else None
    objects, functions = {}, {}
    if debug and debug.is_file():
        # Local names such as "status" can occur in many compilation units.
        unit = None
        for line in subprocess.check_output(['objdump', '-t', debug], text=True).splitlines():
            fields = line.split()
            if len(fields) == 6:
                addr, binding, kind, _, size, name = fields
                key = f'{unit}:{name}' if binding == 'l' else name
                if kind == 'df':
                    unit = name
                elif kind == 'O':
                    objects[key] = (int(addr, 16), int(size, 16))
                elif kind == 'F':
                    functions[key] = int(addr, 16)
    else:
        for line in subprocess.check_output(['nm', '--defined-only', '-DS', binary], text=True).splitlines():
            parts = line.split()
            if len(parts) == 4:
                addr, size, kind, name = parts
                if kind in 'BDR':
                    objects[name] = (int(addr, 16), int(size, 16))
                elif kind == 'T':
                    functions[name] = int(addr, 16)
    return objects, functions


def observations(objects, names):
    watches = {}
    for item in names:
        if isinstance(item, str):
            watches[item] = (*objects[item], False, 0, False)
        elif isinstance(item, dict):
            # A persistent local can point at the simulation even in a
            # stripped build. Resolve it relative to the caller at present.
            slot, skip, length = item['stackPointer'], item['offset'], item['size']
            if slot < 0 or slot % 8 or skip < 0 or length <= 0:
                raise ValueError(f'Invalid stack pointer observation: {item}')
            watches[item['name']] = (slot, length, True, skip, True)
        else:
            # Select scalar fields, not links that vary with address randomization.
            name, skip, length, kind = item
            addr, size = objects[name]
            if (skip < 0 or length <= 0 or kind not in ('pointer', 'object', 'memberPointer')
                    or (skip + length > size if kind == 'object' else size != 8)):
                raise ValueError(f'Invalid observation range: {name}')
            watches[name] = (addr, length, 2 if kind == 'memberPointer' else kind == 'pointer', skip, False)
    return watches


def masks(steps, keys):
    result = []
    for count, pressed in steps:
        if count < 1:
            raise ValueError('Expected positive frame count')
        if isinstance(pressed, list):
            result.extend(masks(pressed, keys) * count)
            continue
        if isinstance(pressed, dict) and len(keys) <= 30:
            if 'click' in pressed:
                x, y = pressed['click']
                if not (0 <= x < 32768 and 0 <= y < 32768):
                    raise ValueError('Invalid click coordinates')
                mask = 0x80000000 | x << 15 | y
            else:
                mask = 0x40000000 | ord(pressed['text'].encode('ascii'))
        else:
            mask = sum(1 << keys.index(key) for key in set(pressed))
        result.extend([mask] * count)
    return result


def read_image(f, arch):
    # Keep raw native pointers in objects and registers. Group nearby x86
    # mappings into linear windows so only a dereference needs translation.
    # Preserve holes within each window and put a guard page between them.
    regions, image = [], bytearray()
    end = 16 << 20
    while header := f.read(16):
        p, size = struct.unpack('<QQ', header)
        if not size or (p | size) % 4096 or p + size > 1 << 53:
            raise ValueError('Invalid process mapping')
        start = p
        if arch == 'amd64':
            if not regions or p > regions[-1][1] + (2 << 20):
                regions.append([p, p, end])
            lo, hi, dst = regions[-1]
            if p < hi:
                raise ValueError('Overlapping process mappings')
            regions[-1][1] = p + size
            start = dst + p - lo
            end = start + size + 4096
        if start < 0x100000 or start + size > MEMORY_MB << 20:
            raise ValueError('Process image exceeds Wasm memory')
        data = f.read(size)
        if len(data) != size:
            raise ValueError('Truncated process mapping')
        image.extend(struct.pack('<II', start, size))
        image.extend(data)
    return regions, image


def record(root, recorder, scene, work, arch):
    binary = root / scene['binary']
    controls = scene['keys']
    keys = list(controls)
    approach = masks(scene['approach'], keys)
    objects, functions = symbols(root, binary)
    watch = observations(objects, scene['observe'])
    step = scene.get('tickStep', 1)
    gl = scene.get('opengl')
    effects = scene.get('effects')
    if effects and (arch != 'amd64' or effects['function'] not in functions):
        raise ValueError('Expected a named x86-64 sound function')
    header = [len(approach), step, len(keys), *controls.values(), len(watch),
              *(word for span in watch.values() for word in span)]
    if arch == 'amd64':
        libs = root / 'usr/lib/x86_64-linux-gnu'
        command = [libs / 'ld-linux-x86-64.so.2', '--library-path', libs, '--preload', recorder, binary,
                   *(root / arg[1:] if arg.startswith('/') else arg for arg in scene['args'])]
    else:
        command = ['qemu-riscv64', '-seed', '1', '-R', f'{MEMORY_MB}M', '-L', root,
                   '-E', f'LD_PRELOAD={recorder}', binary, *scene['args']]
    # No inherited credentials, user home, real input, display or audio.
    # Neither launch is a sandbox. Only run trusted binaries and recipes.
    env = {'HOME': '.', 'SDL_VIDEODRIVER': 'dummy', 'SDL_AUDIODRIVER': 'dummy',
           'SDL_RENDER_DRIVER': 'software'}
    threads = scene.get('threads')
    if threads:
        env.update(GUEST_CPUS=str(threads['cpus']), GUEST_WORKERS=str(threads['workers']), MALLOC_ARENA_MAX='1')
    if gl:
        env.update(GUEST_ROOT=str(root), ALSOFT_DRIVERS='null',
                   SDL_VIDEODRIVER='offscreen', LIBGL_ALWAYS_SOFTWARE='1',
                   GALLIUM_DRIVER='softpipe', MESA_SHADER_CACHE_DISABLE='true', MALLOC_ARENA_MAX='1',
                   LIBGL_DRIVERS_PATH=str(libs / 'dri'),
                   __EGL_VENDOR_LIBRARY_FILENAMES=str(root / 'usr/share/glvnd/egl_vendor.d/50_mesa.json'))
        if gl == 'core':
            # Keep full native rasterization for shader-heavy scenes without
            # softpipe's large scratch mappings or a thread per host core.
            env.update(GALLIUM_DRIVER='llvmpipe', LP_NUM_THREADS='1')
    checks = []
    for i, steps in enumerate(scene['train'] + scene['test']):
        route = masks(steps, keys)
        words = header + approach + route
        # One lap can write a new ghost. No later reference run should
        # find it at startup and change the world before the cut.
        home = work / f'home-{i}' if gl or threads else work
        if home != work:
            home.mkdir()
            env['HOME'] = str(home)
        for path, lines in scene.get('settings', {}).items():
            file = (home / path).resolve()
            if not file.is_relative_to(home):
                raise ValueError('Settings must be inside the capture directory')
            file.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(lines, dict):
                source = (root / lines['copy']).resolve()
                if not source.is_relative_to(root):
                    raise ValueError('Save files must come from the guest installation')
                file.write_bytes(source.read_bytes())
            else:
                file.write_text('\n'.join(lines) + '\n')
        (work / 'procedures.txt').unlink(missing_ok=True)
        with (work / 'native.log').open('ab') as log:
            # Profile training inputs only. The reference and snapshot below
            # always come from a separate run without instrumentation.
            plan = struct.pack(f'<{len(words)}I', *words)
            if gl and scene.get('captureDraws') and not i:
                # The tracer changes the address space. Never take the CPU
                # checkpoint in its process, or give it any post-cut input.
                probe = work / 'draw-probe'
                shutil.copytree(home, probe)
                subprocess.run(['python3', HERE.parent / 'slices/tracegpu.py', 'capture', '--frames',
                                str(len(approach) - 1), work / 'draws', '--', *command],
                               env=dict(env, HOME=str(probe), PATH='/usr/bin:/bin', SNAPSHOT='0'), cwd=probe,
                               input=plan[:4 * (len(header) + len(approach))], stdout=log, check=True, timeout=90)
            if threads and i < len(scene['train']):
                subprocess.run([root / 'usr/bin/valgrind', '--tool=callgrind', '--instr-atstart=no',
                                '--dump-instr=yes', '--compress-pos=no', '--compress-strings=no',
                                f'--extra-debuginfo-path={root}', f'--callgrind-out-file={work}/calls-{i}', *command],
                               env=dict(env, VALGRIND_LIB=str(root / 'usr/libexec/valgrind')), cwd=work,
                               input=plan, stdout=log, stderr=log, check=True, timeout=180)
            subprocess.run(command, env=dict(env, SNAPSHOT=str(int(i == 0))), cwd=work,
                           input=plan, stdout=log, check=True, timeout=90)
        if not i:
            with (work / 'snapshot.bin').open('rb') as f:
                base, pixels, w, h, ticks, held, classes, upper, random, bpp = struct.unpack('<10Q', f.read(80))
                regs = struct.unpack('<64Q', f.read(512))
                if threads:
                    barriers, workers, conditions = {}, [], []
                    while True:
                        addr, count = struct.unpack('<QQ', f.read(16))
                        if not addr:
                            break
                        barriers[addr] = count
                    for _ in range(count):
                        address, mutex, pc, *values = struct.unpack('<11Q', f.read(88))
                        names = ['r4', 'r3', 'r5', 'r12', 'r13', 'r14', 'r15', 'fs']
                        workers.append(dict(barrier=0 if mutex else address, pc=pc & 0xffffffff,
                                            registers=dict(zip(names, map(str, values)))))
                        if mutex:
                            conditions.append([address, mutex, len(workers)])  # main occupies slot zero
                syms = {k: [controls[k], *struct.unpack('<qQ', f.read(16))] for k in keys}
                output, paths = {}, []
                for file, path, offset in iter(lambda: struct.unpack('<3Q', f.read(24)), (0, 0, 0)):
                    output[file] = offset
                    paths.append(path)
                regions, image = read_image(f, arch)
            state = dict(arch=arch, regions=regions, width=w, height=h, ticks=ticks, held=held, pixels=pixels, bpp=bpp,
                         classes=classes, upper=upper, random=random, keys=syms, tickStep=step, output=output, paths=paths,
                         watch={k: [(regs[2] if stack else base) + p, *span]
                                for k, (p, *span, stack) in watch.items()})
            if threads:
                state.update(barriers=barriers, workers=workers, conditions=conditions)
            if 'pointer' in scene:
                state['pointer'] = scene['pointer']
            if effects:
                state['replacements'] = {functions[effects['function']]: 'playSound'}
            if scene.get('openal'):
                state['openal'] = json.loads((work / 'openal.json').read_text())
            if gl:
                state['gpu'] = json.loads((work / 'gpu.json').read_text())
                procedures = work / 'procedures.txt'
                if procedures.exists():
                    state['procedures'] = {int(p, 16): name for p, name in re.findall(
                        r'^(0x[0-9a-f]+) (gl\w+)$', procedures.read_text(), re.M)}
        if gl:
            (work / 'last.bgra').rename(work / f'frame-{i}.bgra')
        # Keep digests, not a movie. After the initial OpenGL framebuffer
        # compare draws, bindings and uniforms rather than the rasterizer.
        path = work / 'frames.bin'
        frames = []
        length = sum(span[1] for span in watch.values())
        with path.open('rb') as f:
            for j in range(len(route) + 1):
                if threads:
                    generations, = struct.unpack('<I', f.read(4))
                clock, = struct.unpack('<I', f.read(4))
                data = f.read(length)
                size = struct.unpack('<I', f.read(4))[0] if j and gl else w * h * 4
                frame = f.read(size)
                if len(frame) != size or not size:
                    raise ValueError('Missing frame or graphics commands')
                frames.append([clock, sha256(data).hexdigest(), sha256(frame).hexdigest()])
                if j and scene.get('openal'):
                    size, = struct.unpack('<I', f.read(4))
                    audio = f.read(size)
                    if len(audio) != size or size % 12:
                        raise ValueError('Bad OpenAL trace')
                    frames[-1].append(sha256(audio).hexdigest())
                if threads:
                    if len(frames[-1]) == 3:
                        frames[-1].append(None)
                    frames[-1].append(generations if j else 0)
                if not i and not j:
                    (work / 'cut.bgra').write_bytes(frame)
            if f.read(1):
                raise ValueError('Unexpected frame count or resolution change')
        path.unlink()
        if i and frames[0] != checks[0]['frames'][0]:
            raise ValueError('Native runs disagree at the cut')
        checks.append(dict(keys=route, frames=frames))
    (work / 'reference.json').write_text(json.dumps(checks))
    return binary, base, regs, state, image
