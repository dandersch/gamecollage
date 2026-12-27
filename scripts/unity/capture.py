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
    parser.add_argument('--gpu', action='store_true', help='use a desktop draw capture at the cut')
    if archive:
        parser.add_argument('archive', nargs='?', type=Path)
        parser.add_argument('--graphics', action='store_true', help='sample materials and reference cameras with OpenGL')
    else:
        parser.add_argument('--pair', action='store_true', help='include the other built Unity cut')
    args = parser.parse_args()
    args.recipe = SRC / (args.game + '.json')
    args.spec = json.loads(args.recipe.read_text())
    args.out = OUT if args.game == 'dont-fall' else OUT / args.game
    return args


def run(*cmd, **kwargs):
    subprocess.run(cmd, check=True, **kwargs)


def installation(path):
    digest = hashlib.sha256()
    for file in sorted(path.rglob('*')):
        if file.is_symlink():
            raise ValueError(f'Unexpected link in player: {file}')
        if file.is_file():
            digest.update(file.relative_to(path).as_posix().encode() + b'\0')
            digest.update(hashlib.sha256(file.read_bytes()).digest())
    return digest.hexdigest()


def unpack(recipe, archive, root):
    player = root / recipe['player']
    if archive.is_dir():
        # Never modify the installation. Validate the private copy before
        # loading any code, including the player's native plugins.
        shutil.copytree(archive, player.parent, symlinks=True, dirs_exist_ok=True)
        if installation(player.parent) != recipe['treeSha256']:
            raise ValueError(f'Wrong installed build: {archive}')
    else:
        if not archive.exists():
            run('curl', '-fL', recipe['url'], '-o', archive)
        if hashlib.sha256(archive.read_bytes()).hexdigest() != recipe['sha256']:
            raise ValueError(f'Wrong player archive: {archive}')
        if zipfile.is_zipfile(archive):
            with zipfile.ZipFile(archive) as game:
                game.extractall(root)
        else:
            run('unar', '-quiet', '-no-directory', '-output-directory', root, archive)
    player.chmod(0o700)
    return player, player.parent / (player.stem + '_Data/Managed')


def capture(recipe, archive, out, graphics, gpu=False):
    graphics = graphics or gpu
    if graphics and 'cameras' not in recipe:
        raise ValueError('This game has no graphics capture recipe')
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        root = Path(tmp)
        player, lib = unpack(recipe, archive, root)
        dll = 'Assembly-CSharp.dll'
        shutil.move(lib / dll, out / dll)
        types = ','.join(recipe['scripts'])
        references = ['mscorlib', 'System', 'System.Core', 'UnityEngine.CoreModule',
                      'UnityEngine.PhysicsModule', 'UnityEngine.JSONSerializeModule', 'UnityEngine.ImageConversionModule', 'netstandard']
        run('mcs', '-target:library', '-nostdlib', '-noconfig',
            *(f'-r:{lib}/{name}.dll' for name in references if (lib / (name + '.dll')).exists()),
            f'-out:{lib}/Probe.dll', SRC / 'Probe.cs', SRC / 'Visuals.cs', SRC / 'Support.cs')
        run('mcs', f'-r:{CECIL}', f'-out:{root}/instrument.exe', SRC / 'Instrument.cs')
        run('mono', root / 'instrument.exe', out / dll, lib / 'Probe.dll',
            *recipe['menu'], recipe['begin'], types, recipe.get('fixed', ''), *recipe.get('ends', []))
        display = ['xvfb-run', '-a'] if graphics else []
        flags = ['-force-glcore', '-screen-width', '640', '-screen-height', '400',
                 '-screen-fullscreen', '0'] if graphics else ['-nographics']
        first = None
        for name, segments in recipe['routes'].items():
            # One character per frame; the probe reads the low four bits.
            keys = ''.join(chr(48 + mask) * count for count, mask in segments)
            extra = recipe['extra']['offset'] if name == recipe['extra']['route'] else 0
            with tempfile.TemporaryDirectory(dir=root) as home:
                log = out / f'{name}.log'
                cameras = recipe.get('cameras', {}).get(name, []) if graphics else []
                # PhysX can put a resting obstacle to sleep one step later.
                # Retry in a fresh player, never merge traces from different cuts.
                for attempt in range(3 if graphics else 1):
                    directory = Path(home) / str(attempt)
                    directory.mkdir(mode=0o700)
                    tracer = []
                    if gpu and extra:
                        if cameras[:1] != [0] or extra not in cameras:
                            raise ValueError('GPU capture needs a render at both snapshots')
                        tracer = ['python3', SRC.parent / 'slices/tracegpu.py', 'capture', '--boundary', 'read',
                                  '--frames', f'0,{cameras.index(extra)}', '--i386', directory / 'gpu', '--']
                    run(*display, 'timeout', '-k', '2', '60' if graphics else '20', *tracer, player, '-batchmode', *flags, '-logFile', log,
                        cwd=root, stdout=subprocess.DEVNULL,
                        env=dict(HOME=directory, XDG_RUNTIME_DIR=directory, PATH='/usr/bin:/bin', CUT_DIR=directory, CUT_TYPES=types,
                                 CUT_GRAPHICS='2' if gpu else str(int(graphics)), CUT_CAMERAS=','.join(map(str, cameras)),
                                 CUT_FRAME=str(recipe['frame']), CUT_SEED=str(recipe['seed']), CUT_INPUT=keys,
                                 CUT_EXTRA=str(extra), CUT_OBSERVE=recipe.get('observe', '')))
                    scene = (directory / 'scene.jsonl').read_bytes()
                    if first is None or first == scene:
                        break
                else:
                    raise ValueError(f'{name} diverged before the cut')
                trace = (directory / 'trace.jsonl').read_text().splitlines()
                frames = [s['frame'] for s in map(json.loads, trace) if s['type'] == recipe.get('fixed', recipe['begin'])]
                end = json.loads(trace[-1])
                count = end['frame'] + 1 if end['type'] in recipe.get('ends', []) else len(keys)
                if not frames or frames != list(range(count)) or 'Exception:' in log.read_text():
                    raise ValueError(f'Incomplete native route: see {log}')
                first = scene
                if extra:
                    shutil.copyfile(directory / 'extra.jsonl', out / 'extra.jsonl')
                    if gpu:
                        shutil.copyfile(directory / 'gpu/draws.json.gz', out / 'draws.json.gz')
                    elif graphics:
                        shutil.copyfile(directory / 'graphics.jsonl', out / 'graphics.jsonl')
                for tick in cameras:
                    shutil.copyfile(directory / f'camera-{tick}.png', out / f'{name}-{tick}.png')
                (out / f'{name}.jsonl').write_text('\n'.join(trace) + '\n')
                print(f'{name}: {len(frames)} native frames')
        (out / 'scene.jsonl').write_bytes(first)


if __name__ == '__main__':
    args = options(archive=True)
    args.out.mkdir(parents=True, exist_ok=True)
    capture(args.spec, args.archive or args.out / ('linux' + Path(args.spec['url']).suffix), args.out, args.graphics, args.gpu)
