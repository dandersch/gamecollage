"""Bind a single desktop GL submission to a moving rigid scene."""
import base64
from collections import Counter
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


def capture(stage, source, trusted, references, demo, wasm):
    data = source.read_bytes()
    if identify(data, trusted) != stage['game'] or 'slots' not in stage or stage.get('firstPerson'):
        raise ValueError('Expected the matching world pack with a translating follow camera')
    pose = stage['frame'][:21 + stage['slots']*12]
    # A captured view can translate but cannot turn or zoom. References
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
            if stage.get('origin') or len(demo) < 6:
                raise ValueError('Discover poses from the opening with at least six input ticks')
            (root / 'tape.json').write_text(json.dumps(dict(actions=stage['actions'], keys=demo)))
            # Sample more densely near the opening, then hold out the end.
            frames = [stage['tick']]
            for divisor in (60, 20, 8, 4, 2, 1):
                frames.append(max(frames[-1]+1, stage['tick'] + len(demo)//divisor))
            options = ['--poses']
        subprocess.run([sys.executable, '-B', SRC.parent / 'slices/tracegpu.py', 'capture', *options,
                        '--frames', ','.join(map(str, frames)),
                        root / 'capture', '--', binary, '--main-pack', root / 'game.pck', '--script', SRC / 'gpu.gd',
                        '--rendering-method', 'gl_compatibility', '--rendering-driver', 'opengl3', '--audio-driver', 'Dummy',
                        '--resolution', '640x400', '--fixed-fps', '60', '--quit-after', str(frames[-1]+3)],
                       env=dict(env, HOME=str(root)), cwd=root, check=True)
        payload = json.loads(gzip.decompress((root / 'capture/draws.json.gz').read_bytes()))
        if not stage['slots']:
            report = json.loads((root / 'capture/poses.json').read_text())
            moving = relocate(payload['frames'], report, stage, demo, wasm)
            payload['eyeSlot'] = len(stage['frame']) - 3
            payload['eye'] = stage['frame'][-3:]
            payload['frames'] = payload['frames'][:1]
            payload['blobs'] = payload['blobs'][:report['openingBlobs']]
        else:
            moving = None
            payload['eye'] = pose[18:21]
    payload['bindings'] = bind(payload['frames'][0]['commands'], pose, moving)
    packed = gzip.compress(json.dumps(payload, separators=(',', ':')).encode(), mtime=0)
    return base64.b64encode(packed).decode()


def relocate(frames, report, stage, demo, wasm):
    draws = [[cmd for cmd in frame['commands'] if cmd[0] == 'draw'] for frame in frames]
    tracks = []
    for track in report['tracks']:
        binding = track['bindings'][0]
        samples = [batch[indices[0]][7][binding['uniform']] for batch, indices in zip(draws[1:], binding['draws'])]
        tracks.append(dict(samples=samples, formats=sorted({s['layout'] for s in track['sources']})))
    if not tracks:
        raise ValueError('No moving uniforms predicted; choose a route with sustained motion')
    camera = report.get('camera')
    if not camera or not camera['sources']:
        raise ValueError('No moving perspective camera predicted from memory')
    opening, *views = camera['samples']
    if any(v['scale'] != opening['scale'] or v['matrix'][:12] != opening['matrix'][:12] for v in views):
        raise ValueError('GPU binding requires fixed camera orientation and field of view')
    tracks.append(dict(samples=[v['matrix'] for v in views], formats=sorted({s['layout'] for s in camera['sources']})))
    ticks = [n-stage['tick'] for n in report['frames']]
    request = dict(keys=demo, ticks=ticks, layouts=report['layouts'], tracks=tracks)
    matches = json.loads(subprocess.check_output(['node', SRC.parent / 'native/poses.mjs', wasm],
                                                 input=json.dumps(request).encode()))
    view = matches.pop()
    if tuple(view['pose']) != columns(opening['matrix']):
        raise ValueError('Opening camera does not match the stripped simulation')
    # Join the opening to later submissions by geometry and exact pose,
    # not by draw order. A disappearing or untracked mover cannot be
    # safely replayed as a static object in the opening frame.
    moving = {}
    stage['poseWords'] = []
    for match, track in zip(matches, report['tracks'], strict=True):
        slot = len(stage['frame'])
        stage['frame'].extend(match['pose'])
        stage['poseWords'].extend(match['words'])
        for binding in track['bindings']:
            mesh = draws[1][binding['draws'][0][0]][2:7]
            key = (binding['uniform'], json.dumps(mesh), tuple(match['pose']))
            if key in moving:
                raise ValueError('Coincident moving draws at the opening')
            moving[key] = slot
    stage['frame'].extend(view['pose'])
    stage['poseWords'].extend(view['words'])
    names = {key[0] for key in moving}
    static = Counter()
    for i, batch in enumerate(draws):
        poses = Counter((name, json.dumps(c[2:7]), columns(c[7][name])) for c in batch for name in names & c[7].keys())
        if not i:
            if any(poses[key] != 1 for key in moving):
                raise ValueError('Missing or ambiguous opening draw')
            static = poses - Counter(moving.keys())
        elif not static <= poses:
            raise ValueError('A draw moved or disappeared without a stable memory binding')
    return moving


def columns(matrix):
    if len(matrix) != 16 or matrix[3::4] != [0, 0, 0, 1]:
        raise ValueError('Model uniform is not consistently affine')
    return struct.unpack('<12f', struct.pack('<12f', *(matrix[i+i//3] for i in range(12))))


def bind(commands, pose, moving):
    # Discover the model uniform by value, not its spelling. Match all
    # columns so unrelated matrices with a similar translation stay fixed.
    slots = set(range(21, len(pose), 12))
    tags = {round(pose[i+9]*8192): i for i in slots}
    if moving:
        slots = set(moving.values())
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
            if moving:
                i = moving.get((name, json.dumps(cmd[2:7]), columns(m)))
            else:
                i = tags.get(round(m[12]*8192))
                if i is not None and any(abs(m[j+j//3] - pose[i+j]) > 0.00005 for j in range(12)):
                    continue
            if i is None:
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
