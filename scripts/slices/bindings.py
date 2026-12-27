"""Bind sampled GL scenes to simulation entities or a stripped Wasm guest."""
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


def inverse_pair(m, inv):
    return len(inv) in (12, 16) and all(
        abs(camera.dot(m[r::4], inv[c:c+4]) - (r == c//4)) < 1e-4
        for c in range(0, len(inv), 4) for r in range(4))


def reduce_repeated(draws, blobs, moving):
    # Repeated high-poly meshes dominate both the color and shadow passes.
    # Cluster indices only; every surviving vertex and attribute is original.
    groups = defaultdict(list)
    for cmd in draws:
        if cmd[2] != 4 or cmd[3] < 6000 or cmd[5] is None or not cmd[6]:
            continue
        attr = cmd[6][0]
        if attr[:5] == [0, 3, 5126, 0, 0]:  # tightly packed float3 positions
            groups[cmd[5], attr[5]].append(cmd)
    for (indices, vertices), group in groups.items():
        if len(group) < 16:
            continue
        points = list(struct.iter_unpack('<3f', blobs[vertices]))
        span = max(max(axis)-min(axis) for axis in zip(*points))
        if not span:
            continue
        for live, resolution in ((False, 18), (True, 44)):
            targets = [cmd for cmd in group if (len(cmd) > 8 and any(i in moving for _, i in cmd[8])) == live]
            if not targets:
                continue
            cells = {}
            ids = [cells.setdefault(tuple(round(x*resolution/span) for x in p), i) for i, p in enumerate(points)]
            reduced = []
            for a, b, c in struct.iter_unpack('<3I', blobs[indices]):
                triangle = ids[a], ids[b], ids[c]
                if len(set(triangle)) == 3:
                    reduced.extend(triangle)
            if not reduced or len(reduced)*4 >= len(blobs[indices]):
                continue
            for cmd in targets:
                cmd[3], cmd[5] = len(reduced), len(blobs)
            blobs.append(struct.pack(f'<{len(reduced)}I', *reduced))


def block_models(draws, blobs, instanced=False):
    blocks = defaultdict(set)
    for cmd in draws:
        if len(cmd) <= 8:
            continue
        # A single buffer can serve multiple draws with different bases.
        # Never scan past the submitted range into stale ring-buffer data.
        base = cmd[7].get('unity_BaseInstanceID', [0])[0] if instanced else 0
        for _, index in cmd[8]:
            blocks[index].update(range(base, min(base + cmd[4], len(blobs[index]) // 128)) if instanced else (0,))
    for index in sorted(blocks):
        data = blobs[index]
        for offset in range(0, len(data)-127, 16):
            m = struct.unpack_from('<16f', data, offset)
            if m[3::4] != (0,0,0,1) or not inverse_pair(m, struct.unpack_from('<16f', data, offset+64)):
                continue
            for instance in sorted(blocks[index]):
                at = offset + instance*128
                if not instance:
                    yield index, offset, m
                    continue
                if at < 0 or at + 128 > len(data):
                    break
                model = struct.unpack_from('<16f', data, at)
                if model[3::4] == (0,0,0,1) and inverse_pair(model, struct.unpack_from('<16f', data, at+64)):
                    yield index, at, model
            break


def discover_blocks(payload, ticks, wasm, routes, length):
    """Match rigid GPU draws to position/quaternion records in a separate guest."""
    blobs = [base64.b64decode(b) for b in payload['blobs']]
    views, models = [], []
    meshes = defaultdict(set)
    for tick, frame in zip(ticks, payload['frames'], strict=True):
        view = camera.discover(frame['commands'], frame['width'], frame['height'], blobs.__getitem__)
        if not view:
            raise ValueError(f'No unique perspective camera at tick {tick}')
        views.append(view['matrix'])
        draws = [cmd for cmd in frame['commands'] if cmd[0] == 'draw' and len(cmd) > 8]
        blocks = {i: m for i, _, m in block_models(draws, blobs)}
        models.append(set(blocks.values()))
        if not tick:
            for cmd in draws:
                meshes[geometry(cmd)].update(blocks[i] for _, i in cmd[8] if i in blocks)

    # Include stationary copies of moving meshes: another input may hit
    # them. The other lanes and any stale copies must stay still in Wasm.
    static = set.intersection(*models)
    opening = sorted({m for group in meshes.values() if group - static for m in group})
    request = dict(ticks=ticks, views=views, routes=routes, length=length, opening=opening,
                   moving=[m not in static for m in opening], models=[sorted(row-static) for row in models])
    script = Path(__file__).resolve().parents[1] / 'unity/rigid.mjs'
    result = json.loads(subprocess.check_output(['node', script, wasm], input=json.dumps(request).encode()))
    payload['frames'] = payload['frames'][:1]
    payload['blobs'] = payload['blobs'][:payload.pop('openingBlobs')]
    return result['words'], [opening[i][12:15] for i in result['slots']], views[0][12:15], result['reversed']


def bind_blocks(payload, positions, camera_position, parts=None):
    """Locate rigid bodies in adjacent std140 model/inverse pairs."""
    frame, = payload['frames']
    blobs = [base64.b64decode(b) for b in payload['blobs']]
    view = camera.discover(frame['commands'], frame['width'], frame['height'], blobs.__getitem__)
    if not view or math.dist(view['matrix'][12:15], camera_position) > .005:
        raise ValueError('GPU view does not match simulation camera')
    world = view['matrix']
    eye = world[12:15]
    draws = [cmd for cmd in frame['commands'] if cmd[0] == 'draw']
    bodies = defaultdict(list)
    scales = {}
    for index, offset, m in block_models(draws, blobs, parts is not None):
        if parts is not None:
            matches = [(slot, tuple(local)) for slot, model, local in parts if math.dist(model, m) < .001]
            if len(matches) > 1:
                raise ValueError('Ambiguous renderer in uniform block')
            if matches:
                bodies[matches[0]].append((index, offset))
            continue
        matches = [i for i, p in enumerate(positions) if math.dist(p, m[12:15]) < .005]
        if not matches:
            continue
        if len(matches) != 1:
            raise ValueError('Ambiguous body in uniform block')
        slot, = matches
        scale = [math.hypot(*m[i:i+3]) for i in (0,4,8)]
        if math.dist(scales.setdefault(slot, scale), scale) > .001:
            raise ValueError('Inconsistent body scale across passes')
        bodies[slot, tuple(scales[slot])].append((index, offset))
    found = len({slot for slot, _ in bodies})
    if found != len(positions):
        raise ValueError(f'Found {found} of {len(positions)} bodies in uniform blocks')
    if parts is not None and len(bodies) != len(parts):
        raise ValueError(f'Found {len(bodies)} of {len(parts)} rigid parts in uniform blocks')

    # Identify the camera in depth, color and sky passes independently.
    # The sky can have different clipping planes. Some shaders only read
    # the first three columns of the view or view-projection matrix.
    basis = [world[4*r+c] if r < 3 else 0 for c in range(3) for r in range(4)]
    # Screen-space passes reconstruct world positions with the inverse
    # view. Its translation has gone through a float matrix inversion;
    # compare the entire pose, allowing a few ulps far from the origin.
    pose = [(-x if 8 <= i < 12 else x) for i, x in enumerate(world)]
    fields = []
    projections = []
    for i, cmd in enumerate(draws):
        for name, v in cmd[7].items():
            # Unbounded reflection volumes encode infinities as strings.
            if len(v) not in (3, 16) or not all(isinstance(x, (int, float)) for x in v):
                continue
            if len(v) == 16 and next(camera.combined([v, eye]), None):
                projections.append(v[:12])
                fields.append((i, name, 'projection'))
            elif len(v) == 3 and math.dist(v, eye) < 1e-5:
                fields.append((i, name, 'eye'))
            elif len(v) == 16 and all(math.isclose(x, y, rel_tol=2e-6, abs_tol=1e-5) for x, y in zip(v, pose)):
                fields.append((i, name, 'camera'))
            elif len(v) == 16 and v[15] == 1 and math.dist(v[12:15], eye) < 1e-5:
                fields.append((i, name, 'center'))
    if not projections:
        raise ValueError('No combined camera projection')
    for i, cmd in enumerate(draws):
        for name, v in cmd[7].items():
            if len(v) == 12 and all(isinstance(x, (int, float)) for x in v) and (math.dist(v, basis) < 1e-5 or v in projections):
                fields.append((i, name, 'basis'))
    reduce_repeated(draws, blobs, {index for refs in bodies.values() for index, _ in refs})
    payload['blobs'].extend(base64.b64encode(b).decode() for b in blobs[len(payload['blobs']):])
    payload.update(camera=world, fields=fields, bodies=[(slot, list(local), refs) for (slot, local), refs in bodies.items()])
    print(f'{found} bodies, {len(bodies)} parts, {sum(map(len, bodies.values()))} block bindings, {len(fields)} camera inputs')


def bind_entities(payload, positions):
    """Infer ordinary-uniform rigid batches for a translating camera."""
    frames = payload['frames']
    views = [camera.discover(f['commands'], f['width'], f['height'], None) for f in frames]
    if not all(views) or len({(v['matrix'][:12], v['scale']) for v in views}) != 1:
        raise ValueError('Expected one fixed camera basis and lens')
    eyes = [v['matrix'][12:15] for v in views]
    paths = list(zip(eyes, positions, strict=True))
    cameras = [key for key in positions[0] if all(key in row and math.dist(row[key], eye) < .001
                                                 for eye, row in paths)]
    if len(set(eyes)) < 2 or len(cameras) != 1:
        raise ValueError('No unique moving camera')

    # Fullscreen passes may have an identity model too. Require distinct
    # translations and a matching inverse (possibly just its normal columns).
    pairs = defaultdict(set)
    for cmd in frames[0]['commands']:
        if cmd[0] != 'draw':
            continue
        for name, m in matrices(cmd):
            for other, inv in cmd[7].items():
                if name != other and inverse_pair(m, inv):
                    pairs[name, other].add(m[12:15])
    candidates = [key for key, origins in pairs.items() if len(origins) > 1]
    if len(candidates) != 1:
        raise ValueError('No unique model and inverse')
    model, inverse = candidates[0]
    projections = set()
    variants = defaultdict(list)
    samples = []
    for index, (frame, (eye, row)) in enumerate(zip(frames, paths)):
        draws, cache = {}, {}
        for cmd in frame['commands']:
            if cmd[0] == 'state':
                color = any(cmd[3][:3])
            if cmd[0] != 'draw' or inverse not in cmd[7]:
                continue
            u = cmd[7]
            if model not in u or not inverse_pair(u[model], u[inverse]):
                raise ValueError('Inconsistent model and inverse')
            origin = tuple(u[model][12:15])
            if origin not in cache:
                matches = [key for key, xyz in row.items() if math.dist(origin, xyz) < .001]
                if len(matches) != 1:
                    raise ValueError(f'No unique entity at {origin}')
                cache[origin] = matches[0]
            draws[id(cmd)] = geometry(cmd), cache[origin], color
            if color:
                variants[index, cmd[1]].append(u)
                projections.update(k for k, v in u.items() if next(camera.combined([v, eye]), None))
        samples.append(draws)
    if len(projections) != 1:
        raise ValueError('No unique view projection')
    vp = projections.pop()

    # Compare within each frame and program so camera motion and near/far
    # shader switches don't masquerade as material changes.
    fields = set()
    for group in variants.values():
        fields.update(k for k, v in group[0].items() if len(v) <= 4 and any(u[k] != v for u in group))
    fields = sorted(fields)

    def rank(cmd):
        # Prefer the variant with shadow inputs. Keep the largest model
        # as its representative so replay enables precise clipping.
        return len(cmd[7]), max(map(abs, cmd[7][model]))

    meshes, materials = defaultdict(set), defaultdict(set)
    templates = {}
    for i, (frame, draws) in enumerate(zip(frames, samples)):
        for cmd in frame['commands']:
            if cmd[0] == 'target':
                target = cmd[1]
            elif cmd[0] == 'state':
                viewport = tuple(cmd[1])
            if id(cmd) not in draws:
                continue
            mesh, key, color = draws[id(cmd)]
            u = cmd[7]
            if vp not in u or (color and any(k not in u for k in fields)):
                raise ValueError('Incompatible shader variants')
            material = tuple(tuple(u[k]) for k in fields) if color else None
            if i:
                if key not in meshes[mesh] or color and key not in materials[mesh, material]:
                    raise ValueError('Geometry or material changed after the opening frame')
                continue
            if color:
                meshes[mesh].add(key)
                materials[mesh, material].add(key)
            batch = target, viewport, mesh, material
            if batch not in templates or rank(cmd) > rank(templates[batch]):
                templates[batch] = cmd

    # A light viewport must be able to draw objects outside the original
    # cascade. Cull the whole mesh group again at the live camera position.
    groups = {id(cmd): sorted(meshes[mesh] if mat is None else materials[mesh, mat])
              for (_, _, mesh, mat), cmd in templates.items()}
    commands, pending, batches = [], [], []
    frame = frames[0]
    for cmd in frame['commands']:
        pending.append(cmd)
        if cmd[0] not in ('draw', 'clear', 'blit'):
            continue
        if cmd[0] == 'draw':
            if id(cmd) in samples[0] and id(cmd) not in groups:
                commands.extend(c for c in pending if c[0] == 'link' or (c[0] == 'texture' and c[5]))
                pending.clear()
                continue
            batches.append(groups.get(id(cmd)))
        commands.extend(pending)
        pending.clear()
    frame.update(commands=commands + pending, draws=len(batches))
    payload.update(camera=cameras[0], model=model, inverse=inverse, vp=vp, batches=batches,
                   frames=frames[:1], blobs=payload['blobs'][:payload.pop('openingBlobs')])
    print(f'{sum(map(len, meshes.values()))} entities, {len(materials)} materials, {len(batches)} draw templates')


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
