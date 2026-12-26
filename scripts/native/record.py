"""Capture a private process image and independent continuations on Linux."""

from hashlib import sha256
import json
from pathlib import Path
import re
import struct
import subprocess


HERE = Path(__file__).resolve().parent
MEMORY_MB = 384


def build_recorder(root, output, arch):
    include = root / 'usr/include'
    target = {'riscv64': 'riscv64-linux-gnu', 'amd64': 'x86_64-linux-gnu'}[arch]
    subprocess.run([target + '-gcc', '-shared', '-fPIC', '-O2', '-Wall', '-Wextra',
                    '-I', include, '-I', include / target, HERE / 'capture.c',
                    HERE / 'present.S', '-o', output], check=True)


def observations(root, binary, names):
    # Optional game-specific telemetry for differential checks and checkpoints.
    # The lifter doesn't need symbol names, source or debug information.
    notes = subprocess.check_output(['readelf', '-n', binary], text=True)
    build = re.search(r'Build ID: (\w+)', notes)
    debug = root / 'usr/lib/debug/.build-id' / build[1][:2] / (build[1][2:] + '.debug') if build else None
    source = ['-S', debug] if debug and debug.is_file() else ['-DS', binary]
    output = subprocess.check_output(['nm', '--defined-only', *source], text=True)
    symbols = {}
    for line in output.splitlines():
        parts = line.split()
        if len(parts) == 4 and parts[2] in 'BDR':
            addr, size, _, name = parts
            symbols[name] = (int(addr, 16), int(size, 16))
    watches = {}
    for item in names:
        if isinstance(item, str):
            watches[item] = (*symbols[item], False, 0)
        else:
            # Select scalar fields, not links that vary with address randomization.
            name, skip, length, kind = item
            addr, size = symbols[name]
            if (skip < 0 or length <= 0 or kind not in ('pointer', 'object')
                    or (size != 8 if kind == 'pointer' else skip + length > size)):
                raise ValueError(f'Invalid observation range: {name}')
            watches[name] = (addr, length, kind == 'pointer', skip)
    return watches


def masks(steps, keys):
    result = []
    for count, pressed in steps:
        if count < 1:
            raise ValueError('Expected positive frame count')
        result.extend([sum(1 << keys.index(key) for key in set(pressed))] * count)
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
    watch = observations(root, binary, scene['observe'])
    header = [len(approach), len(keys), *controls.values(), len(watch),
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
    checks = []
    for i, steps in enumerate(scene['train'] + scene['test']):
        route = masks(steps, keys)
        words = header + approach + route
        with (work / 'native.log').open('ab') as log:
            subprocess.run(command, env=dict(env, SNAPSHOT=str(int(i == 0))), cwd=work,
                           input=struct.pack(f'<{len(words)}I', *words), stdout=log,
                           check=True, timeout=90)
        if not i:
            with (work / 'snapshot.bin').open('rb') as f:
                base, pixels, w, h, ticks, held, classes, upper = struct.unpack('<8Q', f.read(64))
                regs = struct.unpack('<64Q', f.read(512))
                syms = {k: [controls[k], *struct.unpack('<qQ', f.read(16))] for k in keys}
                regions, image = read_image(f, arch)
            state = dict(arch=arch, regions=regions, width=w, height=h, ticks=ticks, held=held, pixels=pixels,
                         classes=classes, upper=upper, keys=syms,
                         watch={k: [base + p, *span] for k, (p, *span) in watch.items()})
        # Keep digests, not a movie, for the comparison. Hash every byte of
        # the watched objects including internal pointers and padding.
        path = work / 'frames.bin'
        frames = []
        length = sum(span[1] for span in watch.values())
        if path.stat().st_size != (len(route) + 1) * (4 + length + w * h * 4):
            raise ValueError('Unexpected frame count or resolution change')
        with path.open('rb') as f:
            for j in range(len(route) + 1):
                clock, = struct.unpack('<I', f.read(4))
                data = f.read(length)
                frame = f.read(w * h * 4)
                frames.append([clock, sha256(data).hexdigest(), sha256(frame).hexdigest()])
                if not i and not j:
                    (work / 'cut.bgra').write_bytes(frame)
        path.unlink()
        if i and frames[0] != checks[0]['frames'][0]:
            raise ValueError('Native runs disagree at the cut')
        checks.append(dict(keys=route, frames=frames))
    (work / 'reference.json').write_text(json.dumps(checks))
    return binary, base, regs, state, image
