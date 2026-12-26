"""Capture a Mono scene and independent native continuations in disposable players."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import zipfile

SRC = Path(__file__).resolve().parent
OUT = SRC.parents[1] / '.cache/unity'
CECIL = next(Path('/usr/lib/mono/gac/Mono.Cecil').glob('0.11*/Mono.Cecil.dll'))


def options(archive=False):
    parser = argparse.ArgumentParser()
    parser.add_argument('--game', choices=['dont-fall', 'kapara'], default='dont-fall')
    if archive:
        parser.add_argument('archive', nargs='?', type=Path)
    else:
        parser.add_argument('--pair', action='store_true', help='include the other built Unity cut')
    args = parser.parse_args()
    args.recipe = SRC / (args.game + '.json')
    args.spec = json.loads(args.recipe.read_text())
    args.out = OUT if args.game == 'dont-fall' else OUT / args.game
    return args


def run(*cmd, **kwargs):
    subprocess.run(cmd, check=True, **kwargs)


def capture(recipe, archive, out):
    if not archive.exists():
        run('curl', '-fL', recipe['url'], '-o', archive)
    if hashlib.sha256(archive.read_bytes()).hexdigest() != recipe['sha256']:
        raise ValueError(f'Wrong player archive: {archive}')
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        root = Path(tmp)
        if zipfile.is_zipfile(archive):
            with zipfile.ZipFile(archive) as game:
                game.extractall(root)
        else:
            run('unar', '-quiet', '-no-directory', '-output-directory', root, archive)
        player = root / recipe['player']
        player.chmod(0o700)
        lib = root / (player.stem + '_Data/Managed')
        dll = 'Assembly-CSharp.dll'
        shutil.move(lib / dll, out / dll)
        types = ','.join(recipe['scripts'])
        references = ['mscorlib', 'System', 'System.Core', 'UnityEngine.CoreModule',
                      'UnityEngine.PhysicsModule', 'UnityEngine.JSONSerializeModule', 'netstandard']
        run('mcs', '-target:library', '-nostdlib', '-noconfig',
            *(f'-r:{lib}/{name}.dll' for name in references if (lib / (name + '.dll')).exists()),
            f'-out:{lib}/Probe.dll', SRC / 'Probe.cs')
        run('mcs', f'-r:{CECIL}', f'-out:{root}/instrument.exe', SRC / 'Instrument.cs')
        run('mono', root / 'instrument.exe', out / dll, lib / 'Probe.dll',
            *recipe['menu'], recipe['begin'], types, recipe.get('fixed', ''), *recipe.get('ends', []))
        first = None
        for name, segments in recipe['routes'].items():
            # One character per frame; the probe reads the low four bits.
            keys = ''.join(chr(48 + mask) * count for count, mask in segments)
            extra = recipe['extra']['offset'] if name == recipe['extra']['route'] else 0
            with tempfile.TemporaryDirectory(dir=root) as home:
                directory = Path(home)
                log = out / f'{name}.log'
                run('timeout', '-k', '2', '20', player, '-batchmode', '-nographics', '-logFile', log,
                    cwd=root, stdout=subprocess.DEVNULL,
                    env=dict(HOME=home, XDG_RUNTIME_DIR=home, PATH='/usr/bin:/bin', CUT_DIR=home, CUT_TYPES=types,
                             CUT_FRAME=str(recipe['frame']), CUT_SEED=str(recipe['seed']), CUT_INPUT=keys,
                             CUT_EXTRA=str(extra), CUT_OBSERVE=recipe.get('observe', '')))
                scene = (directory / 'scene.jsonl').read_bytes()
                trace = (directory / 'trace.jsonl').read_text().splitlines()
                frames = [s['frame'] for s in map(json.loads, trace) if s['type'] == recipe.get('fixed', recipe['begin'])]
                end = json.loads(trace[-1])
                count = end['frame'] + 1 if end['type'] in recipe.get('ends', []) else len(keys)
                if not frames or frames != list(range(count)) or 'Exception:' in log.read_text():
                    raise ValueError(f'Incomplete native route: see {log}')
                if first is not None and first != scene:
                    raise ValueError(f'{name} diverged before the cut')
                first = scene
                if extra:
                    shutil.copyfile(directory / 'extra.jsonl', out / 'extra.jsonl')
                (out / f'{name}.jsonl').write_text('\n'.join(trace) + '\n')
                print(f'{name}: {len(frames)} native frames')
        (out / 'scene.jsonl').write_bytes(first)


if __name__ == '__main__':
    args = options(archive=True)
    args.out.mkdir(parents=True, exist_ok=True)
    capture(args.spec, args.archive or args.out / ('linux' + Path(args.spec['url']).suffix), args.out)
