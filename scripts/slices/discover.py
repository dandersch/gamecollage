"""Draft a playable pair from two trusted, directly playable Godot 3 packs."""

import argparse
import json
from math import hypot
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from compile import GODOT, follow, playing


def horizontal(p, q):
    return p[0] - q[0], p[2] - q[2]


def identify(forward, backward):
    # Each fresh launch measures idle motion before pressing a key. Ignore
    # gravity: falling off a platform isn't evidence of player control.
    samples = [state for run in (forward, backward)
               for state in (run['start'], run['path'][0]['at'], run['end'])]
    if len({s['scene'] for s in samples}) != 1:
        raise ValueError('scene changed during discovery')
    paths = set.intersection(*(set(s['bodies']) for s in samples))
    matches = []
    for path in sorted(paths):
        a, b, c, d, e, f = [s['bodies'][path] for s in samples]
        if max(hypot(*horizontal(p, q)) for p, q in [(a, b), (d, e), (b, e)]) > 0.15:
            continue
        w, s = horizontal(c, b), horizontal(f, e)
        if hypot(*w) < 0.5 or hypot(*s) < 0.3:
            continue
        if w[0] * s[0] + w[1] * s[1] > -0.7 * hypot(*w) * hypot(*s):
            continue
        axis = 0 if abs(w[0]) > abs(w[1]) else 2
        # Leave room for differences in input timing on the next run.
        target = b[axis] + 0.75 * (c[axis] - b[axis])
        matches.append((path, axis, target))
    if len(matches) != 1:
        raise ValueError(f'expected one body responding to W/S in {samples[0]["scene"]}, '
                         f'found {[m[0] for m in matches]}; specify the scene and actor manually')
    return matches[0]


def discover(pack, directory, name):
    print(f'Observing {pack}', flush=True)
    with TemporaryDirectory(dir=directory) as profile:
        subprocess.run(['bash', GODOT, pack, profile, '--discover'], check=True)
        runs = []
        for key in ('W', 'S'):
            with playing(profile):
                runs.append(follow([{'ticks': 60}, {'keys': key, 'ticks': 92}]))
    actor, axis, target = identify(*runs)
    state = runs[0]['start']
    entry = state['scene']
    print(f'  {entry}: {actor}, axis {axis} → {target:.3f}', flush=True)
    return {
        'id': name, 'game': state['game'], 'title': Path(entry).stem.replace('_', ' ').title(),
        'engine': 'godot3', 'pack': os.path.relpath(pack, directory), 'entry': entry, 'actor': actor,
        'goal': 'Hold W to move forward', 'axis': axis, 'target': target,
        'route': [{'keys': 'W', 'axis': axis, 'target': target}],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('packs', type=Path, nargs=2)
    parser.add_argument('recipe', type=Path, help='new private output JSON file')
    args = parser.parse_args()
    scenes = [discover(pack, args.recipe.parent, name) for pack, name in zip(args.packs, ('first', 'second'))]
    with args.recipe.open('x') as output:
        json.dump([{'id': 'first-steps', 'title': 'First steps', 'scenes': scenes}], output, indent=2)
        output.write('\n')


if __name__ == '__main__':
    main()
