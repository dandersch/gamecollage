"""Capture a private process image and independent continuations in QEMU Linux user mode."""

from hashlib import sha256
import json
from pathlib import Path
import struct
import subprocess


HERE = Path(__file__).resolve().parent
MEMORY_MB = 384


def build_recorder(root, output):
    include = root / 'usr/include'
    subprocess.run(['riscv64-linux-gnu-gcc', '-shared', '-fPIC', '-O2', '-Wall', '-Wextra',
                    '-I', include, '-I', include / 'riscv64-linux-gnu', HERE / 'capture.c',
                    HERE / 'present.S', '-o', output], check=True)


def observations(binary, names):
    # Optional game-specific telemetry for differential checks and checkpoints.
    # The lifter doesn't need symbol names, source or debug information.
    output = subprocess.check_output(['riscv64-linux-gnu-nm', '-DS', '--defined-only', binary], text=True)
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
            # Follow a global pointer to a specific range. Heap links in
            # other fields need not have identical addresses in both runs.
            name, skip, length = item
            addr, size = symbols[name]
            if size != 8 or skip < 0 or length <= 0:
                raise ValueError(f'Expected a pointer and byte range: {name}')
            watches[name] = (addr, length, True, skip)
    return watches


def masks(steps, keys):
    result = []
    for count, pressed in steps:
        if count < 1:
            raise ValueError('Expected positive frame count')
        result.extend([sum(1 << keys.index(key) for key in set(pressed))] * count)
    return result


def record(root, recorder, scene, work):
    binary = root / scene['binary']
    controls = scene['keys']
    keys = list(controls)
    approach = masks(scene['approach'], keys)
    watch = observations(binary, scene['observe'])
    header = [len(approach), len(keys), *controls.values(), len(watch),
              *(word for span in watch.values() for word in span)]
    command = ['qemu-riscv64', '-seed', '1', '-R', f'{MEMORY_MB}M', '-L', root,
               '-E', f'LD_PRELOAD={recorder}', binary, *scene['args']]
    # No inherited credentials, user home, real input, display or audio. QEMU
    # user mode is not a sandbox: only run trusted binaries and recipes.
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
                base, pixels, w, h, ticks, held, classes, upper = struct.unpack('<8I', f.read(32))
                regs = struct.unpack('<64Q', f.read(512))
                syms = {k: [controls[k], *struct.unpack('<iI', f.read(8))] for k in keys}
                image = f.read()
            state = dict(width=w, height=h, ticks=ticks, held=held, pixels=pixels,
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
