"""Build a browser cut from the uninstrumented DLL and the captured object graph."""
import json
from capture import SRC, OUT, CECIL, run


def background_random():
    # Idle, before the first pickup: none of the selected scripts draw, but
    # Unity's global generator also advances between Updates. Infer the cadence
    # from consecutive states, never from the values of the spawned objects.
    changes = []
    previous = None
    for row in map(json.loads, (OUT / 'impact.jsonl').read_text().splitlines()):
        if row['type'] != 'SpawnManager':
            continue
        current = list(row['random'].values())
        if previous and previous != current:
            count = next(n for n in range(1, 4) if previous[n:] == current[:-n])
            changes.append((row['frame'], count))
            if len(changes) == 5:
                (first, initial), (second, repeat) = changes[:2]
                period = second - first
                if changes[1:] == [(first + period*i, repeat) for i in range(1, 5)]:
                    return dict(first=first, initial=initial, period=period, repeat=repeat)
                break
        previous = current
    raise ValueError('No periodic background RNG stream')


def slice_game():
    recipe = SRC / 'dont-fall.json'
    run('mcs', '-r:System.Json', f'-r:{CECIL}', f'-out:{OUT}/slice.exe', SRC / 'Slice.cs')
    with (OUT / 'code.json').open('w') as code:
        run('mono', OUT / 'slice.exe', OUT / 'Assembly-CSharp.dll', recipe, stdout=code)
    methods = json.loads((OUT / 'code.json').read_text())
    spec = json.loads(recipe.read_text())
    lines = map(json.loads, (OUT / 'scene.jsonl').read_text().splitlines())
    state = next(lines)
    if state['dt'] != state['fixedDt']:
        raise ValueError('Expected one physics step per Update')
    entities = {}
    for row in lines:
        if 'script' not in row:
            entities[row['id']] = dict(row, scripts={}, yaw=0)
            continue
        fields = entities[row['id']]['scripts'].setdefault(row['script'], {})
        refs = row['refs']
        if row['kind'] == 'List`1' or row['kind'].endswith('[]'):
            fields[row['name']] = refs
        else:
            fields[row['name']] = refs[0] if refs else row['value']
    state.update(entities=entities, nextId=min(entities) - 1, forces=[], tick=0, h=0, v=0,
                 background=background_random())
    print(f'{len(methods)} methods, {sum(map(len, methods.values()))} instructions, {len(entities)} objects')
    cut = dict(snapshot=state, methods=methods, order=list(spec['scripts']))
    (OUT / 'cut.json').write_text(json.dumps(cut, separators=(',', ':')))


if __name__ == '__main__':
    slice_game()
