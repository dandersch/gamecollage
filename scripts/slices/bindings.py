"""Bind a sampled GL scene to the stripped Wasm guest that plays the same inputs."""
import base64
from collections import Counter, defaultdict
import json
import math
from pathlib import Path
import struct
import subprocess

import camera
from poses import LAYOUTS, matrices


def geometry(cmd):
    # Depth and shadow variants can omit normals and UVs. Match the
    # primitive, indices and first vertex stream common to all passes.
    return json.dumps([*cmd[2:6], cmd[6][:1]])


def sample(frame, blobs):
    color = False
    blocks = defaultdict(list)
    for cmd in frame['commands']:
        if cmd[0] == 'state':
            color = any(cmd[3][:3]) and cmd[1] == [0, 0, frame['width'], frame['height']]
        if color and cmd[0] == 'draw' and len(cmd) > 8:
            for _, index in cmd[8]:
                blocks[index].append(cmd)
    found = [(index, p, offset, pairs) for index in blocks
             for p, offset, pairs in camera.perspective(base64.b64decode(blobs[index]))]
    if len(found) != 1:
        raise ValueError(f'Expected one perspective block, found {len(found)}')
    index, projection, offset, pairs = found[0]
    models = defaultdict(Counter)
    for cmd in blocks[index]:
        # Dynamic instance streams (e.g. particles) aren't rigid bodies.
        if any(len(a) > 4 and a[4] for a in cmd[6]):
            continue
        for name, m in matrices(cmd):
            models[name, geometry(cmd)][m] += 1
    return models, [world for _, world in pairs], projection, index, offset


def directions(frames, blobs, blocks, path):
    # In a turning camera, a fixed world direction expressed in view space
    # changes predictably. Look for both packed vectors (light directions)
    # and strided rows of affine transforms (shadow coordinates).
    pointed = []
    for frame, block in zip(frames, blocks):
        refs = defaultdict(set)
        for cmd in frame['commands']:
            if cmd[0] == 'draw' and len(cmd) > 8 and any(i == block for _, i in cmd[8]):
                for name, index in cmd[8]:
                    if index != block:
                        refs[name].add(index)
        pointed.append({k: v.pop() for k, v in refs.items() if len(v) == 1})
    for name in sorted(set.intersection(*(set(r) for r in pointed))):
        indices = [r[name] for r in pointed]
        if len(set(indices)) == 1:
            continue
        data = [base64.b64decode(blobs[i]) for i in indices]
        if len(set(map(len, data))) != 1:
            continue
        end = 0
        for offset in range(0, len(data[0])-11, 16):
            if offset < end:
                continue
            affine = offset+64 <= len(data[0]) and all(
                struct.unpack_from('<16f', b, offset)[3::4] == (0,0,0,1) for b in data)
            end = offset + (64 if affine else 16)
            stride = 16 if affine else 4
            for at in range(offset, offset+(12 if affine else 4), 4):
                vectors = [[struct.unpack_from('<f', b, at+j*stride)[0] for j in range(3)] for b in data]
                if all(v == vectors[0] for v in vectors) or not all(1e-6 < math.hypot(*v) < 1e4 for v in vectors):
                    continue
                # Zoom changes shadow coverage, but not the world axis.
                # Retain the opening scale because we reuse that atlas.
                norm = math.hypot(*vectors[0])
                world = [[camera.dot(m[j:12:4], v)*norm/math.hypot(*v) for j in range(3)] for m, v in zip(path, vectors)]
                if all(math.dist(v, world[0]) < norm*1e-5 for v in world):
                    yield indices[0], at, stride, world[0]


def discover(payload, keys, wasm, start):
    frames, blobs = payload['frames'], payload['blobs']
    samples, views, projections, blocks, offsets = zip(*(sample(f, blobs) for f in frames))
    if len(set(map(len, views))) != 1 or len(set(offsets)) != 1:
        raise ValueError('Perspective block layout changed during capture')
    groups, opening = [], []
    for key in sorted(set.union(*(set(s) for s in samples))):
        rows = [s[key] for s in samples]
        static = rows[0].copy()
        for row in rows[1:]:
            static &= row
        poses = [list((row - static).elements()) for row in rows]
        if not any(poses):
            continue
        if not poses[0] or any(rows[0][m] != 1 for m in poses[0]):
            raise ValueError('Missing or coincident opening geometry')
        groups.append(poses)
        opening.extend((key, m) for m in poses[0])
    ticks = [f['number']-frames[0]['number'] for f in frames]
    fov = [math.degrees(2*math.atan(1/abs(p[5]))) for p in projections]
    request = dict(keys=keys, ticks=ticks, layouts=LAYOUTS, groups=groups, views=views, fov=fov)
    script = Path(__file__).resolve().parents[1] / 'native/poses.mjs'
    result = json.loads(subprocess.check_output(['node', script, wasm], input=json.dumps(request).encode()))

    words, values, flags, slots = [], [], [], {}
    for (key, matrix), match in zip(opening, result['models'], strict=True):
        slot = start + len(words)
        slots[key, matrix] = slot
        if 'flag' in match:
            flags.append([slot, *match['flag']])
        words.extend(match['words'])
        values.extend(matrix[j] for j in LAYOUTS['columns3'])
    path = [v[result['camera']] for v in views]
    payload['eyeSlot'] = start + len(words) + 9
    payload['camera'] = path[0]
    if any(v[:12] != path[0][:12] for v in path):
        payload['viewBlock'] = blocks[0]
        payload['directions'] = list(directions(frames, blobs, blocks, path))
    words.extend(result['words'])
    values.extend(path[0][j] for j in LAYOUTS['columns3'])
    if 'lens' in result:
        # Find the inverse projection by its product, not a fixed offset.
        block, p = base64.b64decode(blobs[blocks[0]]), projections[0]
        inverse = []
        for i in range(0, len(block)-63, 16):
            m = struct.unpack_from('<16f', block, i)
            if all(abs(camera.dot(p[r::4], m[c:c+4]) - (r == c//4)) < 1e-5
                   for r in range(4) for c in range(0, 16, 4)):
                inverse.append(i)
        payload['zoom'] = dict(slot=start+len(words), block=blocks[0], offset=offsets[0], inverse=inverse,
                               scale=[p[0], p[5]])
        words.append(result['lens'])
        values.append(fov[0])

    # Apply the same slots to shadow and depth passes. A sky draw has no
    # model; look for a translation-free copy of the live camera basis.
    names = {name for name, mesh in samples[0]}
    if not names:
        raise ValueError('No rigid model inputs found')
    # An optimized shadow mesh can combine multiple color meshes. Require
    # every sampled pose of a candidate mesh to appear in that pass.
    passes = defaultdict(lambda: [set() for _ in frames])
    for i, frame in enumerate(frames):
        for c in frame['commands']:
            if c[0] == 'draw':
                for name, m in matrices(c):
                    if name in names:
                        passes[name, geometry(c)][i].add(m)
    for key, rows in passes.items():
        if key in samples[0]:
            continue
        matches = [k for k in samples[0] if k[0] == key[0] and samples[0][k]
                   and all(set(s[k]) <= row for s, row in zip(samples, rows))]
        for m in rows[0]:
            sources = [k for k in matches if m in samples[0][k]]
            if len(sources) == 1 and (sources[0], m) in slots:
                slots[key, m] = slots[sources[0], m]
    bindings = []
    for cmd in frames[0]['commands']:
        if cmd[0] != 'draw':
            continue
        fields = [(name, m) for name, m in matrices(cmd) if name in names]
        if len(fields) > 1:
            raise ValueError('Ambiguous model transform')
        if fields:
            name, m = fields[0]
            bindings.append([name, slots.get(((name, geometry(cmd)), m))])
        else:
            bindings.append(None)
            for name, m in matrices(cmd):
                if m[:12] != path[0][:12] or any(m[12:15]):
                    continue
                if all(any(c[0] == 'draw' and c[1] == cmd[1] and (name, v[:12]+(0,0,0,1)) in matrices(c)
                           for c in frame['commands']) for frame, v in zip(frames, path)):
                    scales = [k for k, vec in cmd[7].items() if len(vec) == 4 and
                              struct.unpack('<4f', struct.pack('<4f', *vec)) == (0, projections[0][0], 0, projections[0][5])]
                    bindings[-1] = [name, 'sky', *scales]
    payload['bindings'] = bindings
    payload['frames'] = frames[:1]
    payload['blobs'] = blobs[:payload.pop('openingBlobs')]
    print(f'{len(opening)} object bindings, {len(flags)} lifetime tests, camera {min(fov):.2f}–{max(fov):.2f}°')
    return words, values, flags
