"""Build a browser cut from the uninstrumented DLL and the captured object graph."""
import base64
import gzip
import json
import math
import os
from capture import SRC, OUT, CECIL, run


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
            entities[row['id']] = dict(row, scripts={}, yaw=2 * math.atan2(q['y'], q['w']))
            continue
        fields = entities[row['id']]['scripts'].setdefault(row['script'], {})
        refs = row['refs']
        if row['kind'] == 'List`1' or row['kind'].endswith('[]'):
            fields[row['name']] = refs
        else:
            fields[row['name']] = refs[0] if refs else row['value']
    state.update(entities=entities, nextId=min(entities) - 1, forces=[], waiting=waiting)
    return state


def slice_game():
    recipe = SRC / 'dont-fall.json'
    spec = json.loads(recipe.read_text())
    roots = set()
    first = snapshot(OUT / 'scene.jsonl', roots)
    extra = snapshot(OUT / 'extra.jsonl', roots)
    run('mcs', '-r:System.Json', f'-r:{CECIL}', f'-out:{OUT}/slice.exe', SRC / 'Slice.cs')
    with (OUT / 'code.json').open('w') as code:
        run('mono', OUT / 'slice.exe', OUT / 'Assembly-CSharp.dll', recipe, json.dumps(sorted(roots)), stdout=code)
    methods = json.loads((OUT / 'code.json').read_text())
    print(f'{len(methods)} methods, {sum(map(len, methods.values()))} instructions')
    cut = dict(snapshot=first, extra=extra, methods=methods, order=[s for s, m in spec['scripts'].items() if 'Update' in m])
    (OUT / 'cut.json').write_text(json.dumps(cut, separators=(',', ':')))


def pack(path):
    return base64.b64encode(gzip.compress(path.read_bytes(), mtime=0)).decode()


def bundle():
    deps = OUT / 'deps/node_modules'
    run(deps / '.bin/esbuild', SRC / 'play.mjs', '--bundle', '--format=esm', '--minify',
        f'--outfile={OUT}/play.js', env=dict(os.environ, NODE_PATH=str(deps)))
    site = OUT / 'site'
    site.mkdir(exist_ok=True)
    page = (SRC / 'index.html').read_text()
    page = page.replace('__BUNDLE__', pack(OUT / 'play.js'))
    page = page.replace('__WASM__', pack(deps / 'physx-js-webidl/physx-js-webidl.wasm'))
    page = page.replace('__CREDITS__', (SRC / 'licenses.txt').read_text())
    page = page.replace('__CUT__', (OUT / 'cut.json').read_text().replace('<', r'\u003c'))
    (site / 'index.html').write_text(page)
    print(f'{len(page.encode()):,} bytes offline')


if __name__ == '__main__':
    slice_game()
    bundle()
