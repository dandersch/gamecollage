"""Bind a single desktop GL submission to a moving rigid scene."""
import base64
import gzip
import json
import math
import os
from pathlib import Path
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory

from capture import ENGINE, OUT, SRC, engine, identify

sys.path.append(str(SRC.parent / 'slices'))
import bindings


def capture(stage, source, trusted, references, demo, wasm):
    data = source.read_bytes()
    if identify(data, trusted) != stage['game'] or 'slots' not in stage:
        raise ValueError('Expected the matching world pack')
    pose = stage['frame'][:21 + stage['slots']*12]
    # The tagged observer path only translates the view. References
    # contain the raw x86 float bits, including the field of view at 6.
    if stage['slots']:
        initial = [pose[6], *pose[9:18]]
        for route in references.values():
            for row in route['states']:
                camera = struct.unpack('<10f', struct.pack('<10I', row[6], *row[9:18]))
                if any(not math.isclose(a, b, abs_tol=1e-5) for a, b in zip(camera, initial)):
                    raise ValueError('GPU binding requires fixed camera orientation and field of view')
    elif pose[6] or any(pose[9:21]):
        raise ValueError('Recompile with --memory-poses to remove the camera observer')
    # Encode the slot in the fractional part of X so even coincident
    # surfaces are distinguishable. Only the disposable GL run sees it.
    for i in range(21, len(pose), 12):
        # A late cut can start after a pickup. Supply a nonsingular
        # calibration pose; the live zero basis still suppresses the draw.
        if not any(pose[i:i+3]):
            pose[i:i+9] = [1, 0, 0, 0, 1, 0, 0, 0, 1]
        pose[i+9] = math.floor(pose[i+9]*64)/64 + ((i-21)//12 + 1)/8192
    if 'DISPLAY' not in os.environ:
        raise ValueError('Run --gpu under xvfb-run -a')
    env = {key: os.environ[key] for key in ('PATH', 'DISPLAY', 'XAUTHORITY') if key in os.environ}
    with TemporaryDirectory(dir=OUT) as tmp:
        root = Path(tmp)
        binary = engine(root, source.with_name(ENGINE))
        (root / 'game.pck').write_bytes(data)
        if stage['slots']:
            (root / 'pose.bin').write_bytes(struct.pack(f'<{len(pose)}f', *pose))
            frames, options = [36], []
        else:
            # Only the graphics process replays the lead. The first sampled
            # submission must correspond to the Wasm checkpoint, not spawn.
            lead = stage.pop('lead', [])
            if len(lead) != stage.get('origin', 0) or len(demo) < 6:
                raise ValueError('Pose discovery needs the lead-in and at least six input ticks')
            (root / 'tape.json').write_text(json.dumps(dict(actions=stage['actions'], keys=lead + demo)))
            # Include early motion before objects can disappear.
            ticks = {0, 1, 3, 6, 12, 24} | {len(demo)*j//16 for j in range(1, 17)}
            frames = [stage['tick']+i for i in sorted(ticks) if i <= len(demo)]
            options = ['--single-threaded-scene']
            subprocess.run(['cc', '-O2', '-shared', '-fPIC', SRC / 'gpu.c', '-o', root / 'clock.so', '-ldl'], check=True)
            env['LD_PRELOAD'] = str(root / 'clock.so')
        subprocess.run([sys.executable, '-B', SRC.parent / 'slices/tracegpu.py', 'capture',
                        '--frames', ','.join(map(str, frames)),
                        root / 'capture', '--', binary, '--main-pack', root / 'game.pck', '--script', SRC / 'gpu.gd', *options,
                        '--rendering-method', 'gl_compatibility', '--rendering-driver', 'opengl3', '--audio-driver', 'Dummy',
                        '--resolution', '640x400', '--fixed-fps', '60', '--quit-after', str(frames[-1]+3)],
                       env=dict(env, HOME=str(root)), cwd=root, check=True)
        payload = json.loads(gzip.decompress((root / 'capture/draws.json.gz').read_bytes()))
    if stage['slots']:
        payload['eye'] = pose[18:21]
        payload['bindings'] = bind(payload['frames'][0]['commands'], pose)
    else:
        words, opening, flags = bindings.discover(payload, demo, wasm, len(stage['frame']))
        stage['poseWords'], stage['poseFlags'] = words, flags
        stage['frame'].extend(opening)
        stage['firstPerson'] = stage.get('firstPerson') or ('viewBlock' in payload and any(k >> 8 for k in demo))
    packed = gzip.compress(json.dumps(payload, separators=(',', ':')).encode(), mtime=0)
    return base64.b64encode(packed).decode()


def bind(commands, pose):
    # Discover the model uniform by value, not its spelling. Match all
    # columns so unrelated matrices with a similar translation stay fixed.
    slots = set(range(21, len(pose), 12))
    tags = {round(pose[i+9]*8192): i for i in slots}
    found, names, draws = set(), set(), []
    color = False
    for cmd in commands:
        if cmd[0] == 'state':
            color = any(cmd[3][:3])
        if cmd[0] != 'draw':
            continue
        matched = None
        for name, m in cmd[7].items():
            if len(m) != 16 or m[3::4] != [0, 0, 0, 1]:
                continue
            i = tags.get(round(m[12]*8192))
            if i is None or any(abs(m[j+j//3] - pose[i+j]) > 0.00005 for j in range(12)):
                continue
            names.add(name)
            matched = i
            if color:
                found.add(i)
        draws.append((cmd[7], matched))
    if not slots or found != slots:
        raise ValueError(f'Missing color draws for slots {sorted((i-21)//12 for i in slots-found)}')
    print(f'{len(found)} slots in {len(draws)} draws, model uniforms: {sorted(names)}')
    # Other submissions using the same model input (e.g. terrain) must
    # also move relative to the camera, but retain their initial transform.
    bindings = []
    for uniforms, slot in draws:
        candidates = names.intersection(uniforms)
        if len(candidates) > 1 or any(len(uniforms[name]) != 16 for name in candidates):
            raise ValueError('Ambiguous model transform')
        bindings.append([candidates.pop(), slot] if candidates else None)
    return bindings
