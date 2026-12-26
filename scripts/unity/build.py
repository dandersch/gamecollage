"""Build a browser cut from the uninstrumented DLL and the captured object graph."""
import base64
import gzip
import json
import math
import os
from capture import SRC, OUT, CECIL, options, run


def snapshot(path, roots):
    lines = map(json.loads, path.read_text().splitlines())
    state = next(lines)
    if state['dt'] != state['fixedDt']:
        raise ValueError('Expected one physics step per Update')
    entities = {}
    waiting = []
    for row in lines:
        if 'wake' in row:
            name = row['type']
            roots.add(row['owner'] + '/' + name)
            fields = {'<>1__state': row['state'], '<>4__this': row['id']}
            for kind in ('int', 'vector'):
                fields.update(zip(row[kind + 'Names'], row[kind + 's'], strict=True))
            waiting.append(dict(type=name, scripts={name: fields}, wake=row['wake']))
            continue
        if 'script' not in row:
            q = row['rotation']
            scripts = {name: {} for name in row.pop('components')}
            entities[row['id']] = dict(row, scripts=scripts, yaw=2 * math.atan2(q['y'], q['w']))
            continue
        fields = entities[row['id']]['scripts'][row['script']]
        refs = row['refs']
        if row['kind'] == 'Vector3':
            fields[row['name']] = row['vector']
        elif row['kind'] == 'List`1' or row['kind'].endswith('[]'):
            fields[row['name']] = refs
        else:
            fields[row['name']] = refs[0] if refs else row['value']
    state.update(entities=entities, nextId=min(entities) - 1, forces=[], waiting=waiting)
    return state


def live_frame(path, snapshot):
    """Turn the first camera's draws into material batches, not a list of poses."""
    with gzip.open(path) as stream:
        data = json.load(stream)
    frame, = data['frames']
    entities = [e for e in snapshot['entities'].values() if e['surface'] >= 0 and not e['prefab']]
    camera, = [e for e in snapshot['entities'].values() if e['fov']]
    commands, pending, batches = [], [], []
    seen, materials = set(), set()
    # Unity's forward path uses the same depth mesh for all four cascades.
    # Each light viewport must see even surfaces outside it at capture time.
    depth_mesh = None
    for cmd in frame['commands']:
        op = cmd[0]
        if op == 'target':
            target = cmd[1]
        if op == 'state':
            viewport = tuple(cmd[1])
        pending.append(cmd)
        if op not in ('draw', 'clear', 'blit'):
            continue
        if op == 'draw':
            u = cmd[7]
            batch = None
            if 'hlslcc_mtx4x4unity_WorldToObject[0]' in u:
                pose = u['hlslcc_mtx4x4unity_ObjectToWorld[0]']
                matches = [e for e in entities if math.dist(pose[12:15], [e['position'][a] for a in 'xyz']) < .001]
                if len(matches) != 1:
                    raise ValueError(f'Ambiguous GPU pose at {pose[12:15]}')
                batch = matches[0]['surface']
                if 'unity_LightShadowBias' in u:
                    depth_mesh = depth_mesh or cmd[2:7]
                    if depth_mesh != cmd[2:7]:
                        raise ValueError('Expected one shared depth mesh')
                    if u['unity_LightShadowBias'][1]:
                        batch = 'casters'
                else:
                    materials.add(batch)
                key = target, viewport, batch
                if key in seen:
                    # Front-to-back sorting puts the shadow-receiving variant
                    # first. Preserve resource definitions, not repeated binds.
                    commands.extend(c for c in pending if c[0] == 'link' or (c[0] == 'texture' and c[5]))
                    pending.clear()
                    continue
                seen.add(key)
            batches.append(batch)
        commands.extend(pending)
        pending.clear()
    if not materials or materials != {e['surface'] for e in entities}:
        raise ValueError('Missing forward material at the cut')
    frame.update(commands=commands + pending, draws=len(batches))
    data.update(camera=camera['id'], batches=batches)
    print(f'{len(entities)} renderers, {len(batches)} draw templates')
    return base64.b64encode(gzip.compress(json.dumps(data, separators=(',', ':')).encode(), mtime=0)).decode()


def slice_game(args):
    recipe, spec, out = args.recipe, args.spec, args.out
    roots = set()
    first = snapshot(out / 'scene.jsonl', roots)
    extra = snapshot(out / 'extra.jsonl', roots)
    if spec.get('legacyPatchFriction'):
        first['legacyPatchFriction'] = extra['legacyPatchFriction'] = True
    run('mcs', '-r:System.Json', f'-r:{CECIL}', f'-out:{out}/slice.exe', SRC / 'Slice.cs')
    with (out / 'code.json').open('w') as code:
        run('mono', out / 'slice.exe', out / 'Assembly-CSharp.dll', recipe, json.dumps(sorted(roots)), stdout=code)
    methods = json.loads((out / 'code.json').read_text())
    print(f'{len(methods)} methods, {sum(map(len, methods.values()))} instructions')
    update = 'FixedUpdate' if 'fixed' in spec else 'Update'
    # The snapshot starts at the clock callback. Earlier FixedUpdates have
    # already run, so execute them after physics, before the next clock tick.
    callbacks = [s for s, m in spec['scripts'].items() if update in m]
    clock = callbacks.index(spec['fixed']) if 'fixed' in spec else 0
    cut = dict(game=args.game, snapshot=first, extra=extra, methods=methods,
               update=update, order=dict(before=callbacks[clock:], after=callbacks[:clock]))
    if args.gpu:
        cut['gpu'] = live_frame(out / 'draws.json.gz', first)
    elif any(e.get('surface', -1) >= 0 for e in first['entities'].values()):
        world, *rows = map(json.loads, (out / 'graphics.jsonl').read_text().splitlines())
        world['meshes'] = [row for row in rows if 'vertices' in row]
        world['surfaces'] = [row for row in rows if 'atlas' in row]
        cut['graphics'] = world
    (out / 'cut.json').write_text(json.dumps(cut, separators=(',', ':')))


def pack(path):
    return base64.b64encode(gzip.compress(path.read_bytes(), mtime=0)).decode()


def bundle(args):
    out = args.out
    data = (out / 'cut.json').read_text()
    if args.pair:
        other = OUT if args.game == 'kapara' else OUT / 'kapara'
        data = '[' + data + ',' + (other / 'cut.json').read_text() + ']'
    package(out, data, 'managed.mjs', {'shared': OUT / 'deps/node_modules/physx-js-webidl/physx-js-webidl.wasm'})


def package(out, data, entry, wasm):
    deps = OUT / 'deps/node_modules'
    run(deps / '.bin/esbuild', SRC / entry, '--bundle', '--format=esm', '--minify',
        f'--outfile={out}/play.js', env=dict(os.environ, NODE_PATH=str(deps)))
    site = out / 'site'
    site.mkdir(exist_ok=True)
    page = (SRC / 'index.html').read_text()
    page = page.replace('__BUNDLE__', pack(out / 'play.js'))
    page = page.replace('__WASM__', '\n'.join(
        f'<script id="wasm-{name}" type="application/octet-stream">{pack(path)}</script>'
        for name, path in wasm.items()))
    page = page.replace('__CREDITS__', (SRC / 'licenses.txt').read_text())
    page = page.replace('__CUT__', data.replace('<', r'\u003c'))
    (site / 'index.html').write_text(page)
    print(f'{len(page.encode()):,} bytes offline')


if __name__ == '__main__':
    args = options()
    slice_game(args)
    bundle(args)
