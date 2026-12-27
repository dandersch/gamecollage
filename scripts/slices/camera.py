"""Identify a perspective camera from a full-size color pass, without shader names."""
from collections import defaultdict
import math
import struct


def dot(a, b):
    return sum(x*y for x, y in zip(a, b))


def axes(m):
    # In a centered perspective transform the first two rows are scaled
    # camera axes, and clip W is signed distance along the viewing axis.
    x, y, z, w = (m[i:12:4] for i in range(4))
    sx, sy = math.hypot(*x), math.hypot(*y)
    if not (sx > 0 and sy > 0 and abs(dot(w, w)-1) < 1e-5 and math.hypot(*z) > 0):
        return
    x, y = tuple(v/sx for v in x), tuple(v/sy for v in y)
    if max(abs(dot(a, b)) for a, b in ((x, y), (x, w), (y, w), (x, z), (y, z))) > 1e-5:
        return
    return x, y, w, sx, sy


def combined(uniforms):
    # A separate eye vector must project to X = Y = W = 0, Z != 0. Do not use
    # the origin inferred by inverting the matrix: that loses float bits.
    for m in uniforms:
        if len(m) != 16 or not (basis := axes(m)):
            continue
        x, y, w, sx, sy = basis
        for v in uniforms:
            if len(v) not in (3, 4):
                continue
            zero = [math.isclose(dot(m[i:12:4], v), -m[12+i], rel_tol=2e-6, abs_tol=1e-5) for i in range(4)]
            if zero == [True, True, False, True]:
                yield (*x, 0, *y, 0, *(-a for a in w), 0, *v[:3], 1), (sx, sy)


def perspective(block):
    # std140 matrices can start at any vec4 boundary. Look for a
    # perspective projection and a mutually inverse pair of rigid poses.
    matrices = {struct.unpack_from('<16f', block, i): i for i in range(0, len(block)-63, 16)}
    projections = [m for m in matrices if m[11] in (-1, 1) and m[14] and all(map(math.isfinite, m))
                   and not any(m[i] for i in (1, 2, 3, 4, 6, 7, 8, 9, 12, 13, 15)) and axes(m)]
    if not projections:
        return
    rigid = [m for m in matrices if m[3::4] == (0, 0, 0, 1) and all(map(math.isfinite, m)) and
             all(abs(dot(m[i:i+3], m[j:j+3]) - (i == j)) < 1e-5 for i in (0, 4, 8) for j in (0, 4, 8))]
    pairs = [(view, world) for view in rigid for world in rigid
             if all(abs(dot(view[i::4], world[j:j+4]) - (i == j//4)) < 1e-4
                    for j in (0, 4, 8, 12) for i in range(3))]
    for p in projections:
        if pairs:
            yield p, matrices[p], pairs


def separate(block, origins):
    for p, _, pairs in perspective(block):
        views = []
        for view, world in pairs:
            # Resolve the direction of the inverse pair using distinct
            # model centers in the actual draw set, not matrix order.
            count = 0
            for origin in origins:
                x, y, z = (dot(view[i::4], origin) for i in range(3))
                if max(abs(x*p[0]), abs(y*p[5])) < z*p[11]:
                    count += 1
            views.append((count, world))
        views.sort(reverse=True)
        if views and views[0][0] >= 2 and (len(views) == 1 or views[0][0] > views[1][0]):
            yield views[0][1], (abs(p[0]), abs(p[5]))


def discover(commands, width, height, read):
    blocks = defaultdict(set)
    candidates = set()
    color = False
    for c in commands:
        if c[0] == 'state':
            color = any(c[3][:3]) and c[1] == [0, 0, width, height]
        if not color or c[0] != 'draw':
            continue
        uniforms = [struct.unpack(f'<{len(v)}f', struct.pack(f'<{len(v)}f', *v)) for v in c[7].values()
                    if len(v) in (3, 4, 16) and all(isinstance(x, (int, float)) for x in v)]
        candidates.update(combined(uniforms))
        if len(c) > 8:
            for _, ref in c[8]:
                blocks[read(ref)].update(m[12:] for m in uniforms if len(m) == 16 and m[3::4] == (0, 0, 0, 1))
    for block, origins in blocks.items():
        if len(origins) >= 2:
            candidates.update(separate(block, origins))
    # Multiple plausible views (e.g. a mirror or portal) need more evidence.
    if len(candidates) == 1:
        matrix, scale = candidates.pop()
        return dict(matrix=matrix, scale=scale, fov=math.degrees(2*math.atan(1/scale[1])))
