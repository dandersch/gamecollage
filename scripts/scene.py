"""Compile installed games at selected frames into an offline HTML file."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from unity.player import package

SRC = Path(__file__).resolve().parent
CACHE = SRC.parent / '.cache/scenes'


def compiler(path, args):
    if path.is_file() and path.suffix == '.pck':
        game = 'godot'
        command = [sys.executable, '-Bu', SRC / 'godot/build.py']
        if args.gpu:
            command.append('--memory-poses')
        if args.trust_pck or args.gpu:
            command = ['xvfb-run', '-a', *command]
            for digest in args.trust_pck:
                command.extend(['--trust-pck', digest])
    elif args.trust_unity and (path / 'UnityPlayer.so').is_file():
        from unity.capture import installation
        # Select the trusted digest here. The native builder checks its own
        # disposable copy again before loading any player code.
        digest = installation(path)
        if digest not in args.trust_unity:
            raise ValueError(f'Untrusted Unity installation: {path}')
        game = 'unity-' + digest
        command = ['xvfb-run', '-a', sys.executable, '-Bu', SRC / 'unity/native.py', '--discover', digest]
        if args.unity_graphics or args.gpu:
            command.append('--' + (args.unity_graphics or 'gpu'))
    elif (path / 'UnityPlayer.so').is_file():
        if args.gpu:
            raise ValueError('Use --trust-unity with --gpu to discover a Unity game')
        for game in ('dont-fall', 'bowling', 'rocket'):
            spec = json.loads((SRC / f'unity/{game}.json').read_text())
            if (path / Path(spec['player']).name).is_file():
                break
        else:
            raise ValueError(f'No supported Unity executable in {path}')
        command = [sys.executable, '-Bu', SRC / 'unity/native.py', '--game', game]
        if game in ('bowling', 'rocket'):
            command = ['xvfb-run', '-a', *command]
    else:
        raise ValueError(f'Expected a supported Unity installation, Godot PCK or built cut: {path}')
    return game, [*command, '--source', path]


def build(path, window, args):
    if (path / 'cut.json').is_file():
        if window:
            raise ValueError('Tracing a new interval requires the installation, not an existing slice')
        return path  # Explicit reuse of a previous build, still verified below.
    game, command = compiler(path, args)
    if window:
        command.extend(['--window', *window])
    # Never build into an existing capture. A failed build must leave the
    # previous verified image and its matching references intact.
    out = Path(tempfile.mkdtemp(dir=CACHE, prefix=game+'-'))
    subprocess.run([*command, '--out', out], check=True)
    print(f'Reuse this build: {out}', flush=True)
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cut', action='append', required=True, nargs=3, metavar=('GAME', 'ROUTE', 'FRAME'),
                        help='installation or build, route name or input JSON, FRAME, START:END or marked; repeat to cycle through games')
    parser.add_argument('--trust-pck', action='append', default=[], metavar='SHA256',
                        help='allow an unfamiliar Godot pack to run as your user; repeat for each trusted digest')
    parser.add_argument('--trust-unity', action='append', default=[], metavar='SHA256',
                        help='discover controls instead of using Unity recipes; repeat for each trusted installation')
    parser.add_argument('--gpu', action='store_true', help='bind intercepted graphics for Godot worlds and discovered Unity games')
    parser.add_argument('--unity-graphics', choices=('gpu', 'measure'),
                        help='capture graphics for discovered Unity games instead of the physics view')
    parser.add_argument('-o', '--output', type=Path, default=CACHE / 'site/index.html')
    args = parser.parse_args()
    if args.output.suffix != '.html':
        parser.error('Choose an .html output file')
    for item in args.cut:
        source, route, frame = item
        if frame == 'marked' and route.endswith('.json'):
            recording = json.loads(Path(route).read_bytes())
            frame = item[2] = f"{recording['from']}:{recording['to']}"
        bounds = frame.split(':')
        if len(bounds) > 2 or not all(n.isascii() and n.isdecimal() for n in bounds) or (
                len(bounds) == 2 and int(bounds[0]) >= int(bounds[1])):
            parser.error('Choose a frame or a nonempty START:END interval')
        if route.endswith('.json') and len(bounds) != 2:
            parser.error('Choose START:END for a recording file')
        source = Path(source).resolve()
        if source.is_dir() and (source / 'UnityPlayer.so').exists() and (
                args.output.resolve().is_relative_to(source) or CACHE.resolve().is_relative_to(source)):
            parser.error('Keep all output outside the installation')
    CACHE.mkdir(mode=0o700, parents=True, exist_ok=True)
    cuts, modules = [], {}
    for source, route, frame in args.cut:
        window = [route, *frame.split(':')] if ':' in frame else None
        root = build(Path(source).resolve(), window, args)
        cut = json.loads((root / 'cut.json').read_text())
        game = cut['game']
        if game in modules or (game not in ('squash', 'blaster', 'racing', 'platformer', 'bowling', 'rocket', 'native')
                               and not re.fullmatch('(?:world|unity)-[0-9a-f]{64}', game)):
            parser.error('Choose distinct supported native games')
        if window:
            route, frame = 'clip', '0'
        saved = subprocess.check_output(['node', SRC / 'native/moment.mjs', root, route, frame])
        if int(frame):
            cut['saved'] = json.loads(saved)
        cuts.append(cut)
        modules[game] = root / 'step.wasm'
    args.output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.output.parent) as tmp:
        package(Path(tmp), json.dumps(cuts), 'native-play.mjs', modules)
        (Path(tmp) / 'site/index.html').replace(args.output)
    print(args.output)


if __name__ == '__main__':
    main()
