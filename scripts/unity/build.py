"""Build a browser cut from the uninstrumented DLL and the captured object graph."""
import json
from capture import SRC, OUT, CECIL, run


def slice_game():
    recipe = SRC / 'dont-fall.json'
    spec = json.loads(recipe.read_text())
    lines = map(json.loads, (OUT / 'scene.jsonl').read_text().splitlines())
    state = next(lines)
    if state['dt'] != state['fixedDt']:
        raise ValueError('Expected one physics step per Update')
    entities = {}
    roots, waiting = [], []
    for row in lines:
        if 'script' not in row:
            entities[row['id']] = dict(row, scripts={}, yaw=0)
            continue
        if row['kind'] == 'Coroutine':
            name = row['name']
            roots.append(row['script'] + '/' + name)
            fields = {'<>1__state': row['value'], '<>4__this': row['id']}
            waiting.append(dict(type=name, scripts={name: fields}, wake=row['refs'][0]))
            continue
        fields = entities[row['id']]['scripts'].setdefault(row['script'], {})
        refs = row['refs']
        if row['kind'] == 'List`1' or row['kind'].endswith('[]'):
            fields[row['name']] = refs
        else:
            fields[row['name']] = refs[0] if refs else row['value']
    state.update(entities=entities, nextId=min(entities) - 1, forces=[], tick=0, h=0, v=0, waiting=waiting)
    run('mcs', '-r:System.Json', f'-r:{CECIL}', f'-out:{OUT}/slice.exe', SRC / 'Slice.cs')
    with (OUT / 'code.json').open('w') as code:
        run('mono', OUT / 'slice.exe', OUT / 'Assembly-CSharp.dll', recipe, json.dumps(roots), stdout=code)
    methods = json.loads((OUT / 'code.json').read_text())
    print(f'{len(methods)} methods, {sum(map(len, methods.values()))} instructions, {len(entities)} objects')
    cut = dict(snapshot=state, methods=methods, order=[s for s, m in spec['scripts'].items() if 'Update' in m])
    (OUT / 'cut.json').write_text(json.dumps(cut, separators=(',', ':')))


if __name__ == '__main__':
    slice_game()
