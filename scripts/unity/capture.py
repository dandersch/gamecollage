"""Capture a Mono scene and independent native continuations in disposable players."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile

SRC = Path(__file__).resolve().parent
OUT = SRC.parents[1] / '.cache/unity'
CECIL = next(Path('/usr/lib/mono/gac/Mono.Cecil').glob('0.11*/Mono.Cecil.dll'))


def run(*cmd, **kwargs):
    subprocess.run(cmd, check=True, **kwargs)


def capture(recipe, archive, out):
    if not archive.exists():
        run('curl', '-fL', recipe['url'], '-o', archive)
    if hashlib.sha256(archive.read_bytes()).hexdigest() != recipe['sha256']:
        raise ValueError(f'Wrong player archive: {archive}')
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        root = Path(tmp)
        with zipfile.ZipFile(archive) as game:
            game.extractall(root)
        player = root / (recipe['player'] + '.x86_64')
        player.chmod(0o700)
        lib = root / (recipe['player'] + '_Data/Managed')
        dll = 'Assembly-CSharp.dll'
        shutil.move(lib / dll, out / dll)
        types = ','.join(recipe['scripts'])
        run('mcs', '-target:library', '-nostdlib', '-noconfig', f'-lib:{lib}',
            '-r:netstandard,mscorlib,System,System.Core,UnityEngine.CoreModule,'
            'UnityEngine.PhysicsModule,UnityEngine.JSONSerializeModule',
            f'-out:{lib}/Probe.dll', SRC / 'Probe.cs')
        run('mcs', f'-r:{CECIL}', f'-out:{root}/instrument.exe', SRC / 'Instrument.cs')
        run('mono', root / 'instrument.exe', out / dll, lib / 'Probe.dll',
            *recipe['menu'], recipe['begin'], types)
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
                             CUT_EXTRA=str(extra)))
                scene = (directory / 'scene.jsonl').read_bytes()
                trace = (directory / 'trace.jsonl').read_text().splitlines()
                frames = [s['frame'] for s in map(json.loads, trace) if s['type'] == recipe['begin']]
                if frames != list(range(len(keys))) or 'Exception:' in log.read_text():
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
    OUT.mkdir(parents=True, exist_ok=True)
    recipe = json.loads((SRC / 'dont-fall.json').read_text())
    capture(recipe, Path(sys.argv[1]) if len(sys.argv) > 1 else OUT / 'linux.zip', OUT)
