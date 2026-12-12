"""Spatial cut for Godot 3 text scenes exported by Qodot, in scene coordinates."""

from itertools import product
from math import floor, isfinite
import re
import struct


def trace_box(traces, padding):
    if not isfinite(padding) or padding <= 0:
        raise ValueError('expected a positive region padding')
    if any('bounds' not in t for t in traces):
        raise ValueError('capture fresh traces with player bounds before cutting a region')
    positions = [point for t in traces for point in t['bounds']]
    if not positions or any(len(p) != 3 or not all(map(isfinite, p)) for p in positions):
        raise ValueError('invalid trace bounds')
    return [(min(axis) - padding, max(axis) + padding) for axis in zip(*positions)]


class Region:
    def __init__(self, box, sight):
        self.box = box
        # One cell of slack covers sparse rays and the gap between the
        # collision surface and the corresponding visible mesh.
        self.cells = {(x + dx, y + dy, z + dz) for x, y, z in sight
                      for dx, dy, dz in product((-1, 0, 1), repeat=3)}

    def intersects(self, points):
        # Keep whole primitives crossing a face, even if all vertices lie outside.
        axes = [(min(axis), max(axis)) for axis in zip(*points)]
        if all(b >= lo and a <= hi for (lo, hi), (a, b) in zip(self.box, axes, strict=True)):
            return True
        if not self.cells:
            return False
        spans = [range(floor(a / 8), floor(b / 8) + 1) for a, b in axes]
        return any(cell in self.cells for cell in product(*spans))


def compact(region, vertices, faces):
    indices = {}
    kept = []
    for face in faces:
        if region.intersects([vertices[i] for i in face]):
            kept.append(tuple(indices.setdefault(i, len(indices)) for i in face))
    return list(indices), kept


def numbers(values):
    return ', '.join(map(str, values))


def move_spawn(data, position):
    if len(position) != 3 or not all(map(isfinite, position)):
        raise ValueError('invalid position')
    # The actor moves relative to an instanced spawn. Translate the parent
    # so the camera rig and player use the same frame of reference.
    pattern = (r'(?m)^(\[node name="[^"\n]+_Player" parent="QodotMap" instance=ExtResource\( \d+ \)\]\n'
               r'transform = Transform\( (?:[^,\n]+, ){9})[^)\n]+\)')
    text, count = re.subn(pattern, lambda m: m[1] + numbers(position) + ' )', data.decode())
    if count != 1:
        raise ValueError('expected one Qodot player spawn')
    return text.encode()


def cut_mesh(block, region, counts):
    header, *surfaces = re.split(r'(?m)^surfaces/\d+ = ', block)
    output = [header]
    for surface in surfaces:
        fields = dict(re.findall(r'^"(\w+)": (.+?)(?:,)?$', surface, re.M))
        # This layout has float32 XYZ followed by 12 bytes of packed attributes
        # per vertex, and a 16-bit triangle index stream. Preserve seams and UVs.
        if fields['format'] != '97559' or fields['primitive'] != '4' or int(fields['vertex_count']) >= 65536:
            raise ValueError('unsupported Godot ArrayMesh format')
        data, indices = [bytes(map(int, fields[key].removeprefix('PoolByteArray(').removesuffix(')').split(',')))
                         for key in ('array_data', 'array_index_data')]
        if len(data) != int(fields['vertex_count']) * 24 or len(indices) != int(fields['index_count']) * 2:
            raise ValueError('inconsistent ArrayMesh lengths')
        vertices = list(struct.iter_unpack('<3f12x', data))
        order, faces = compact(region, vertices, struct.iter_unpack('<3H', indices))
        counts['triangles'][0] += len(indices) // 6
        counts['triangles'][1] += len(faces)
        if not faces:
            continue
        if len(faces) * 6 != len(indices):
            data = b''.join(data[24*i:24*i+24] for i in order)
            indices = b''.join(struct.pack('<3H', *face) for face in faces)
            # Keep the original conservative AABB, material and vertex format.
            for key, value in [('array_data', f'PoolByteArray( {numbers(data)} )'),
                               ('array_index_data', f'PoolByteArray( {numbers(indices)} )'),
                               ('vertex_count', str(len(order))), ('index_count', str(len(faces) * 3))]:
                surface = surface.replace(f'"{key}": {fields[key]}', f'"{key}": {value}')
        output.append(f'surfaces/{len(output)-1} = {surface}')
    if len(output) == 1:
        raise ValueError('no world geometry intersects the trace')
    return ''.join(output)


def vectors(block):
    components = re.search(r'PoolVector3Array\( ([^)]+)\)', block)[1].split(',')
    values = iter(map(float, components))
    return list(zip(values, values, values, strict=True))


def cut_navigation(block, region, counts):
    vertices = vectors(block)
    faces = [tuple(map(int, face.split(','))) for face in re.findall(r'PoolIntArray\( ([^)]+)\)', block)]
    order, kept = compact(region, vertices, faces)
    if not kept:
        raise ValueError('empty navigation region')
    counts['polygons'] = [len(faces), len(kept)]
    points = numbers(v for i in order for v in vertices[i])
    polygons = ', '.join(f'PoolIntArray( {numbers(face)} )' for face in kept)
    block = re.sub(r'(?m)^vertices = .*', f'vertices = PoolVector3Array( {points} )', block)
    return re.sub(r'(?m)^polygons = .*', f'polygons = [ {polygons} ]', block)


def cut_scene(data, box, sight=()):
    region = Region(box, sight)
    blocks = re.split(r'(?m)(?=^\[(?:node|ext_resource|sub_resource|editable|connection) )', data.decode())
    resources = {int(re.search(r'id=(\d+)', b)[1]): i for i, b in enumerate(blocks) if b.startswith('[sub_resource ')}
    counts = {kind: [0, 0] for kind in ('triangles', 'brushes', 'entities')}
    removed = set()
    for i, block in enumerate(blocks):
        header = block.partition('\n')[0]
        if header.startswith('[sub_resource type="NavigationMesh"'):
            blocks[i] = cut_navigation(block, region, counts)
        if not header.startswith('[node '):
            continue
        name = re.search(r'name="([^"]+)"', header)[1]
        parent = re.search(r'parent="([^"]+)"', header)
        if not parent or name in ('QodotMap', 'entity_0_worldspawn', 'entity_0_mesh_instance',
                                  'Navigation', 'NavigationMeshInstance'):
            if '\ntransform =' in block:
                raise ValueError(f'expected scene-space geometry: {name}')
        if not parent:
            continue
        parent = parent[1]
        if parent == 'QodotMap/entity_0_worldspawn':
            if name == 'entity_0_mesh_instance':
                if re.search(r'(?m)^material/\d+ = (?!null)', block):
                    raise ValueError('cannot renumber surfaces with material overrides')
                mesh = resources[int(re.search(r'mesh = SubResource\( (\d+) \)', block)[1])]
                blocks[mesh] = cut_mesh(blocks[mesh], region, counts)
                blocks[i] = re.sub(r'(?m)^material/\d+ = null\n', '', block)
            elif 'type="CollisionShape"' in header:
                shape = resources[int(re.search(r'shape = SubResource\( (\d+) \)', block)[1])]
                if '\ntransform =' in block or 'type="ConvexPolygonShape"' not in blocks[shape]:
                    raise ValueError(f'unsupported world collision: {name}')
                counts['brushes'][0] += 1
                if region.intersects(vectors(blocks[shape])):
                    counts['brushes'][1] += 1
                else:
                    blocks[i] = ''
        elif parent == 'QodotMap' and 'instance=ExtResource(' in header:
            transform = re.search(r'transform = Transform\( ([^)]+)\)', block)
            if not transform or '_Obj_' in name or name.endswith('_Player'):
                continue
            origin = list(map(float, transform[1].split(',')[-3:]))
            counts['entities'][0] += 1
            if region.intersects([origin]):
                counts['entities'][1] += 1
            else:
                removed.add(name)
                blocks[i] = ''
        elif parent.startswith('QodotMap/') and parent.split('/')[1] in removed:
            blocks[i] = ''

    if not counts['triangles'][1] or not counts['brushes'][1]:
        raise ValueError('expected a Qodot world with meshes and collision')
    # Godot orders internal resources before their users. Walk backwards so
    # discarded colliders don't leave a body of unused point arrays behind.
    live = set()
    for i in reversed(range(len(blocks))):
        block = blocks[i]
        if block.startswith('[sub_resource ') and int(re.search(r'id=(\d+)', block)[1]) not in live:
            blocks[i] = ''
            continue
        live.update(map(int, re.findall(r'SubResource\( (\d+) \)', block)))
    steps = 1 + sum(b.startswith(('[ext_resource ', '[sub_resource ')) for b in blocks)
    blocks[0] = re.sub(r'load_steps=\d+', f'load_steps={steps}', blocks[0])
    text = ''.join(blocks)
    if removed.intersection(re.findall(r'QodotMap/([^"/]+)', text)):
        raise ValueError('a removed entity still has references')
    return text.encode(), counts
