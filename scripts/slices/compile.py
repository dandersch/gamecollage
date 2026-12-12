"""Trace installed games, repack each scene, compare it to the source and compose a site."""

import argparse
from base64 import b64decode
from contextlib import contextmanager
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
from math import dist, hypot
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread


HERE = Path(__file__).resolve().parent
GODOT = HERE.parent / 'prepare-godot.sh'
DEUS = HERE / 'deus.mjs'


class LocalFiles(SimpleHTTPRequestHandler):
    def do_GET(self):
        if self.path == '/favicon.ico':
            self.send_response(204)
            self.end_headers()
        else:
            super().do_GET()

    def log_request(self, *args):
        pass


@contextmanager
def preview(directory):
    # Never serve the installation root or expose a profiling origin on the LAN.
    handler = partial(LocalFiles, directory=str(directory))
    with ThreadingHTTPServer(('127.0.0.1', 0), handler) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield f'http://127.0.0.1:{server.server_port}/'
        finally:
            server.shutdown()
            worker.join()


def browser(*args):
    return subprocess.check_output(['agent-browser', '--session', f'trace-{os.getpid()}', *args],
                                   env=dict(os.environ, AGENT_BROWSER_DEFAULT_TIMEOUT='150000'),
                                   text=True, timeout=180)


@contextmanager
def playing(directory):
    with preview(directory) as url:
        try:
            browser('open', 'about:blank')
            browser('set', 'viewport', '512', '288', '2')
            browser('open', url)
            ready = 'window.sceneState?.error || window.sceneState?.tick >= 48 || window.deusExViewer?.status().ready'
            try:
                browser('wait', '--fn', ready)
            except subprocess.CalledProcessError:
                # A synchronous WASM boot can outlast CDP's 30 s evaluation.
                if browser('eval', f'Boolean({ready})').strip() != 'true':
                    print(browser('console')[-2000:], file=sys.stderr)
                    raise
            browser('eval', (HERE / 'probe.js').read_text())
            browser('eval', 'sample()')
            yield
        finally:
            browser('close')


def follow(steps):
    # Don't hold a single CDP evaluation open across a multi-leg walk.
    route = json.dumps(steps) if steps else ''
    browser('eval', f'window.run = null; probe({route}).then(v => window.run = v, '
                    'e => window.run = {error: e.message}); void 0')
    browser('wait', '--fn', '!!window.run')
    result = json.loads(browser('eval', 'window.run'))
    if 'error' in result:
        raise ValueError(result['error'])
    return result


def capture(directory, screenshot, trace=None, *, route=None, approach=None):
    with playing(directory):
        if approach:
            path = follow(approach)
            screenshot.with_suffix('.json').write_text(json.dumps(path, indent=2) + '\n')
            # Only observations from this point should determine the playable region.
            browser('eval', 'window.resetBounds()')
        browser('screenshot', screenshot.resolve())
        samples = follow(route)
        if trace:
            trace.write_text(browser('eval', 'window.packTrace ? packTrace() : packageTrace()'))
        else:
            misses = json.loads(browser('eval', 'window.packageTrace?.().misses ?? []'))
            if misses:
                raise ValueError(f'omitted exports read during playback: {misses[:5]}')
        return samples


def check(entry, source, candidate):
    directions = []
    for run in (source, candidate):
        a, b = run['start'], run['end']
        if a.get('error') or b.get('error'):
            raise ValueError(a.get('error') or b.get('error'))
        if a['scene'] != entry or b['scene'] != entry or b['tick'] <= a['tick']:
            raise ValueError(f'wrong or stalled scene: {run}')
        delta = [y - x for x, y in zip(a['position'], b['position'], strict=True)]
        length = hypot(*delta)
        if length < 0.25:
            raise ValueError(f'no player movement: {run}')
        directions.append([v / length for v in delta])
    a, b = source['start'], candidate['start']
    if dist(a['position'], b['position']) > 0.5 or a.get('health') != b.get('health'):
        raise ValueError(f'spawn mismatch: {a} vs {b}')
    if (a.get('mission') != b.get('mission') or
            set(source['end'].get('music', [])) != set(candidate['end'].get('music', []))):
        raise ValueError('mission or audio streams changed')
    # Software rendering changes elapsed time per frame, hence distance.
    if dist(*directions) > 0.5:
        raise ValueError(f'movement direction changed: {directions}')


def frame_difference(before, after):
    frames = [subprocess.check_output(['magick', path, '-depth', '8', 'rgb:-']) for path in (before, after)]
    return sum(abs(a - b) for a, b in zip(*frames, strict=True)) / (255 * len(frames[0]))


def compile_scene(scene, args, output, work):
    entry, name = scene['entry'], scene['id']
    print(f'Profiling {name}: {entry}', flush=True)
    trace = work / f'{name}.json'
    before, after = work / f'{name}-source.png', work / f'{name}-slice.png'
    cruelty = scene['game'] == 'Cruelty Squad'
    godot = cruelty or scene.get('engine') == 'godot3'
    approach, route = scene.get('approach'), scene.get('route')
    if 'moment' in scene and (godot or approach):
        raise ValueError(f'{name}: a moment replaces the approach and requires Deus Ex')
    with TemporaryDirectory(dir=work) as temp:
        profile = Path(temp) / 'profile'
        if godot:
            if not cruelty and (approach or 'padding' in scene):
                raise ValueError(f'{name}: spatial cutting and repositioning require the Qodot adapter')
            source = args.pack if cruelty else args.recipe.parent / scene['pack']
            if not source:
                raise ValueError('missing Cruelty Squad pack')
            launch = [entry, '--cruelty-squad' if cruelty else scene['actor'], scene.get('button', '')]
            subprocess.run(['bash', GODOT, source, profile, *launch], check=True,
                           env=dict(os.environ, TRACE='1'))
        elif scene['game'] == 'Deus Ex':
            if not args.deus:
                raise ValueError('missing Deus Ex directory')
            deus = ['node', DEUS, args.deus, entry]
            if 'moment' in scene:
                deus.extend(['--save', args.recipe.parent / scene['moment']])
            if approach:
                # SaveCurrentLevel renumbers objects. Profile the saved world
                # in a clean browser, never reuse offsets from the approach.
                origin, save = Path(temp) / 'entrance', work / f'{name}.dxs'
                subprocess.run([*deus, origin], check=True)
                with playing(origin):
                    path = follow(approach)
                    save.write_bytes(b64decode(json.loads(browser('eval', 'captureLevel().toBase64()'))))
                    (work / f'{name}-source.json').write_text(json.dumps(path, indent=2) + '\n')
                deus.extend(['--save', save])
            subprocess.run([*deus, profile], check=True)
        else:
            raise ValueError(f"no launcher for {scene['game']}")
        reference = capture(profile, before, trace, route=route, approach=approach if godot else None)

    if godot:
        output.mkdir()
        pack = output / 'godot.pck'
        options = ['--padding', str(scene['padding'])] if 'padding' in scene else []
        if approach:
            options.extend(['--spawn', *map(str, reference['start']['position'])])
        if cruelty:
            options.extend(['--boundary', 'res://Levels/*.tscn', '--boundary', 'res://Cutscenes/*.tscn'])
            if args.compact:
                options.append('--compact')
        subprocess.run([sys.executable, HERE / 'godot.py', source, pack, trace, *options], check=True)
        subprocess.run(['bash', GODOT, pack, output, *launch], env=dict(os.environ, TRACE='0'), check=True)
    else:
        subprocess.run([*deus, output, trace], check=True)
    candidate = capture(output, after, route=route)
    error = frame_difference(before, after)
    results = {'reference': reference, 'slice': candidate, 'meanAbsoluteRgbError': error}
    (work / f'{name}-comparison.json').write_text(json.dumps(results, indent=2) + '\n')
    check(entry, reference, candidate)
    if error > 0.04:
        raise ValueError(f'{name}: starting frames differ by {error:.2%}; inspect {before} and {after}')
    subprocess.run(['magick', after, '-quality', '82', output / 'cover.webp'], check=True)
    print(f'Checked {name}: spawn, movement and {error:.2%} mean RGB error', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('pack', type=Path, nargs='?', help='crueltysquad.pck')
    parser.add_argument('deus', type=Path, nargs='?', help='Deus Ex install directory')
    parser.add_argument('destination', type=Path, help='new private build directory')
    parser.add_argument('--recipe', type=Path, default=HERE / 'pairs.json')
    parser.add_argument('--compact', action='store_true', help='trim Cruelty Squad music and UI font preloads')
    args = parser.parse_args()
    scenes = args.destination / 'scenes'
    work = args.destination / 'evidence'
    site = args.destination / 'site'
    args.destination.mkdir(parents=True)
    scenes.mkdir()
    work.mkdir()
    for pair in json.loads(args.recipe.read_text()):
        for scene in pair['scenes']:
            name = scene['id']
            if not name.isascii() or not name.replace('-', '').isalnum():
                raise ValueError(f'invalid scene id: {name}')
            if not (scenes / name).exists():
                compile_scene(scene, args, scenes / name, work)
    subprocess.run(['node', HERE / 'compose.mjs', scenes, site, args.recipe], check=True)
    print(f'Serve only {site}. Compare source and slice screenshots and traces in {work}.')


if __name__ == '__main__':
    main()
