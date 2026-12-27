"""Record one or two installed games on the desktop CPU and build playable clips."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import struct
import subprocess
import sys
from tempfile import mkdtemp, TemporaryDirectory
from threading import Lock
import time
import traceback

from scene import CACHE, SRC, compiler
from unity.player import package
from godot import record as godot
from native import window


def compiler_reply(build, progress=None):
    for line in build.stdout:
        if line.startswith('studio:'):
            return line[7:].strip()
        print(line, end='', flush=True)
        if progress is None:
            continue
        if 'matched the original recording' in line or line.startswith('Checking '):
            progress['phase'] = 'Checking alternate inputs'
        elif 'routes need x86 expansion' in line or line.startswith('Retraining '):
            progress['phase'] = 'Expanding coverage' if ', 0/' not in line else 'Verifying playback'
        elif 'matched the resumed desktop' in line or 'Desktop continuation matched' in line:
            progress['phase'] = 'Verifying playback'
    if build.wait():
        raise RuntimeError('Compilation failed')


class Preview:
    """Keep only the latest build's compilers and desktop images alive."""
    def __init__(self):
        self.resources = ExitStack()
        self.workers = {}
        self.page = None

    def close(self):
        self.workers.clear()
        self.page = None
        self.resources.close()

    def play(self):
        tags = ''.join(f'<meta name="trainer" content="{key}" data-game="{game}">'
                       for key, (game, _) in self.workers.items())
        return self.page.replace(b'<title>', tags.encode() + b'<title>', 1)

    def repair(self, key, body):
        game, build = self.workers[key]
        build.stdin.write(body.hex() + '\n')
        build.stdin.flush()
        reply = compiler_reply(build)
        if not reply or reply in ('400', '422'):
            return int(reply or 502), None
        # Publish one module without replacing the other game's repairs.
        at = self.page.index(f'<script id="wasm-{game}"'.encode())
        start = self.page.index(b'>', at) + 1
        end = self.page.index(b'<', start)
        packed = reply.encode()
        self.page = self.page[:start] + packed + self.page[end:]
        return 200, packed


def compile_takes(takes, pair, progress, leases, preview=None):
    # The browser selects indices into this server's own recording. It
    # cannot supply a filename, package, command line or even a new input.
    with leases:
        tmp = leases.enter_context(TemporaryDirectory(dir=CACHE))
        roots = []
        for index, (command, take, image) in enumerate(takes):
            root = Path(tmp) / str(index)
            roots.append(root)
            recording = root.with_suffix('.json')
            recording.write_text(json.dumps(take))
            progress.update(current=index+1, phase='Tracing desktop code')
            cmd = [*command, '--out', root, '--window', recording, str(take['from']), str(take['to'])]
            if image:
                private = root.with_suffix('.image')
                private.write_text(json.dumps(image))
                cmd.extend(['--studio-image', private])
            if preview:
                cmd.append('--studio-trainer')
                if '--quick' in command:
                    cmd.append('--on-demand')
            build = leases.enter_context(subprocess.Popen(cmd, stdin=subprocess.PIPE if preview else None,
                stdout=subprocess.PIPE, text=True, pass_fds=(image['fd'],) if image else ()))
            reply = compiler_reply(build, progress)
            if preview:
                if reply != 'ready':
                    raise RuntimeError('Trainer stopped before verification')
                preview.workers[secrets.token_urlsafe(24)] = take['game'], build
        if pair:
            roots.append(pair)
        root = roots[0]
        if len(roots) > 1:
            progress['phase'] = 'Packing offline HTML'
            cuts = [json.loads((root / 'cut.json').read_text()) for root in roots]
            modules = {cut['game']: root / 'step.wasm' for cut, root in zip(cuts, roots)}
            if len(modules) != len(cuts):
                raise ValueError('Choose two distinct games')
            root = Path(tmp)
            package(root, json.dumps(cuts), 'native-play.mjs', modules)
        page = (root / 'site/index.html').read_bytes()
        if preview:
            preview.resources = leases.pop_all()
            preview.page = page
        return page


def track(stack, source, args, index, rehearsal=()):
    if source:
        game, command = compiler(source, args)
    else:
        game, command = 'godot', [sys.executable, '-Bu', SRC / 'godot/build.py']
    if args.quick:
        command.append('--quick')
    images = {} if args.compile else None
    if game == 'godot':
        def open_game(prefix):
            return godot.desktop(stack, source, prefix, args.trust_pck, images)
    else:
        if CACHE.is_relative_to(source):
            raise ValueError('Keep the studio cache outside the installation')
        if game == 'bowling' and args.play:
            raise ValueError('Pin contacts vary across launches. Record a fresh throw with --compile instead.')
        sys.path.insert(0, str(SRC / 'unity'))
        from unity.native import desktop
        def open_game(prefix):
            return desktop(stack, source, prefix, game, images, rehearsal)

    data, advance = open_game([])
    data.update(track=index, compiler=args.compile)
    tape, frames = [], []
    owner = None
    ended = False

    def take(leases, session, start, end):
        if session != owner or not 0 <= start < end <= len(tape):
            raise ValueError('Stale or invalid selection')
        image = None
        if images and min(images) <= start:
            # Forking a new timeline can drop the recorder's references
            # during a build. Keep just this image until the job finishes.
            lease, fd, mark = images[max(at for at in images if at <= start)]
            leases.callback(os.close, os.dup(lease))
            image = dict(mark, fd=os.dup(fd))
            leases.callback(os.close, image['fd'])
            if start:
                before = frames[start-1]
                image['stage'] = dict(mark['stage'], frame=struct.unpack(f'<{len(before)//4}f', before))
        return command, {'game':data['game'], 'from':start, 'to':end, 'keys':tape[:end],
                         'observations':sha256(b''.join(frames[start:end])).hexdigest()}, image

    def step(offset, keys, session, resume=False):
        nonlocal advance, ended, owner
        # A new browser handoff always starts on a clean desktop. Return
        # only the digest of the old observations and the new frame(s).
        prefix = offset if resume else 0
        if resume:
            offset = 0
        # Seeking only previews local poses. A new branch replays the known
        # prefix on a fresh desktop player before accepting the first key.
        if offset and (owner != session or offset > len(tape) or ended and offset == len(tape)):
            return None
        if offset < len(tape) or not advance:
            stack.close()
            current, advance = open_game(tape[:offset])
            pose = current['stage']['frame']
            if current['game'] != data['game'] or (offset and struct.pack(f'<{len(pose)}f', *pose) != frames[offset-1]):
                advance = None
                raise ValueError('Desktop player diverged during rewind')
            del tape[offset:], frames[offset:]
            ended = False
        owner = session
        for key in keys:
            try:
                frame, ended = advance(key, len(tape))
            except Exception:
                advance = None
                stack.close()
                raise
            tape.append(key)
            frames.append(frame)
            if ended:
                break
        if resume:
            if len(tape) <= prefix:
                return None
            return sha256(b''.join(frames[:prefix])).digest() + b''.join(frames[prefix:])
        return b''.join(frames[offset:])

    return data, step, take


def retake(args):
    # A rehearsal can change contact ordering. Never relax an existing
    # recording's digest check: create new takes and verify those instead.
    CACHE.mkdir(mode=0o700, parents=True, exist_ok=True)
    out = Path(mkdtemp(dir=CACHE, prefix='retake-'))
    takes = []
    with ExitStack() as leases:
        for i, (source, path) in enumerate(zip(args.source, args.retake, strict=True)):
            previous = json.loads(path.read_bytes())
            match previous:
                case {'game': str(game), 'keys': list(keys), 'from': start, 'to': end} if (
                        type(start) is type(end) is int and 0 <= start < end == len(keys) <= 5400):
                    pass
                case _:
                    raise ValueError(f'Expected a Save inputs recording with a marked interval: {path}')
            window.validate(game, keys)
            with ExitStack() as player:
                data, step, select = track(player, source, args, i, keys if game.startswith('unity-') else ())
                if data['game'] != game or end > data['ticks']:
                    raise ValueError(f'Wrong source or duration for {path}')
                step(0, keys, i)
                command, take, image = select(leases, i, start, end)
                takes.append((command, take, image))
            if previous.get('observations') and previous['observations'] != take['observations']:
                print(f'{path}: desktop observations changed; verifying the new take only', flush=True)
            saved = out / f'take-{i+1}.json'
            saved.write_text(json.dumps(take))
            print(f'Recorded {start}:{end} in {saved}', flush=True)
        page = compile_takes(takes, args.pair, {}, leases)
    (out / 'index.html').write_bytes(page)
    print(out / 'index.html')


def record(stack, args, pool):
    CACHE.mkdir(mode=0o700, parents=True, exist_ok=True)
    tracks = [track(stack.enter_context(ExitStack()), source, args, i) for i, source in enumerate(args.source or [None])]
    cuts = [data for data, _, _ in tracks]
    if len({cut['game'] for cut in cuts}) != len(cuts):
        raise ValueError('Choose two distinct games')
    token = secrets.token_urlsafe(24)
    lock = Lock()
    job = None
    progress = {}
    preview = Preview() if args.train else None
    if preview:
        stack.callback(preview.close)
    with TemporaryDirectory(dir=CACHE) as tmp:
        if args.play:
            builds = [json.loads((root / 'cut.json').read_bytes()) for root in args.play]
            for cut, build in zip(cuts, builds):
                if (cut['game'] != build['game'] or build['snapshot'] != dict(tick=0, inputs=[], dt=cut['snapshot']['dt'])
                        or 'origin' in build['stage'] or not 0 < build['ticks'] <= cut['ticks']
                        or cut['stage']['frame'] != build['stage']['frame']):
                    raise ValueError(f"Expected a matching full build starting at frame zero for {cut['game']}")
                cut['ticks'] = build['ticks']
            modules = {cut['game']: root / 'step.wasm' for cut, root in zip(cuts, args.play)}
            package(Path(tmp), json.dumps(builds), 'native-play.mjs', modules)
        else:
            data = dict(cuts=cuts, token=token, compiler=args.compile, paired=bool(args.pair), train=args.train)
            package(Path(tmp), json.dumps(data), '../record.mjs', {})
        html = (Path(tmp) / 'site/index.html').read_bytes()
        if args.play:
            # The offline export only copies whitelisted head elements.
            html = html.replace(b'<title>', f'<meta name="desktop" content="{token}"><title>'.encode(), 1)

    class Handler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'

        def log_request(self, *args):
            pass  # One request per browser paint.

        def send(self, mime, body):
            self.send_response(200)
            self.send_header('Content-Type', mime)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path.split('?')[0] in ('/', '/index.html'):
                return self.send('text/html; charset=utf-8', html)
            if preview and self.path.startswith('/preview/'):
                with lock:
                    if not preview.page or self.path != '/preview/' + progress['id']:
                        return self.send_error(404)
                    body = preview.play()
                return self.send('text/html; charset=utf-8', body)
            if not args.compile or self.headers.get('X-Recorder') != token:
                return self.send_error(404)
            with lock:
                if self.path == '/progress':
                    report = dict(progress)
                    if job:
                        report['seconds'] = int(time.monotonic() - report.pop('started'))
                        if job.done():
                            report['phase'] = 'failed' if job.exception() else 'ready'
                    return self.send('application/json', json.dumps(report).encode())
                if job and self.path == '/result/' + progress['id'] and job.done() and not job.exception():
                    body = preview.page if preview else job.result()
                else:
                    return self.send_error(404)
            self.send('application/octet-stream', body)

        def build(self, session, ranges):
            nonlocal job
            with lock, ExitStack() as leases:
                if job and not job.done():
                    return self.send_error(409)
                if len(ranges) != 2*len(tracks):
                    return self.send_error(400)
                try:
                    takes = [take(leases, session, *ranges[i*2:i*2+2]) for i, (_, _, take) in enumerate(tracks)]
                except ValueError:
                    return self.send_error(409)
                if preview:
                    preview.close()
                progress.update(id=secrets.token_hex(8), ranges=ranges, started=time.monotonic(),
                                current=1, phase='Tracing desktop code')
                job = pool.submit(compile_takes, takes, args.pair, progress, leases.pop_all(), preview)
            self.send('text/plain', b'Building')

        def do_POST(self):
            repair = self.path == '/repair' and preview is not None
            if not repair and self.headers.get('X-Recorder') != token:
                return self.send_error(403)
            resume = self.path == '/resume' and bool(args.play)
            length = self.headers.get('Content-Length', '')
            limit = max(c['ticks'] for c in cuts) if resume or repair else 12
            lower, upper = (4, 4*limit) if repair else (12, 12 + 4*limit)
            if (self.headers.get('Transfer-Encoding') or not length.isascii() or not length.isdigit() or
                    len(length) > 5 or not lower <= int(length) <= upper or int(length) % 4):
                return self.send_error(400)
            self.connection.settimeout(10)
            body = self.rfile.read(int(length))
            if len(body) != int(length):
                return self.send_error(400)
            if repair:
                key = self.headers.get('X-Checkpoint')
                with lock:
                    if not preview.page or key not in preview.workers:
                        return self.send_error(403)
                    try:
                        status, packed = preview.repair(key, body)
                    except (OSError, RuntimeError):
                        traceback.print_exc()
                        return self.send_error(502)
                if status != 200:
                    return self.send_error(status)
                return self.send('text/plain', packed)
            session, index, offset, *keys = struct.unpack(f'<{len(body)//4}I', body)
            if self.path == '/compile' and args.compile:
                return self.build(session, [index, offset, *keys])
            if not resume and self.path != '/step':
                return self.send_error(404)
            if not keys or index >= len(tracks):
                return self.send_error(400)
            cut, step, _ = tracks[index]
            if resume and not 1 <= len(keys) - offset <= 12:
                return self.send_error(400)
            if (0 if resume else offset) + len(keys) > cut['ticks']:
                return self.send_error(400)
            try:
                window.validate(cut['game'], keys)
            except ValueError:
                return self.send_error(400)
            with lock:
                try:
                    result = step(offset, keys, session, resume)
                except Exception:
                    traceback.print_exc()
                    return self.send_error(422)
            if result is None:
                return self.send_error(409)
            self.send('application/octet-stream', result)

    with ThreadingHTTPServer(('127.0.0.1', args.port), Handler) as server:
        mode = 'Playing' if args.play else 'Recording'
        print(f'{mode} {", ".join(c["game"] for c in cuts)} on port {server.server_port}', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            with lock:
                pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, action='append', help='Godot PCK or Unity installation; repeat for two tracks')
    parser.add_argument('--trust-pck', action='append', default=[], metavar='SHA256',
                        help='allow this exact pack to execute as your user; requires xvfb-run -a')
    parser.add_argument('--trust-unity', action='append', default=[], metavar='SHA256',
                        help='run this exact Mono installation as your user and discover movement; requires xvfb-run -a')
    parser.add_argument('--gpu', action='store_true', help='bind intercepted graphics for Godot worlds and discovered Unity games')
    parser.add_argument('--unity-graphics', choices=('gpu', 'measure'),
                        help='capture graphics for discovered Unity games when compiling a take')
    parser.add_argument('--port', type=int, default=8080)
    parser.add_argument('--play', action='append', type=Path, metavar='BUILD',
                        help='play an existing cut with desktop fallback; one build per source, in order')
    parser.add_argument('--retake', action='append', type=Path, metavar='TAKE',
                        help='record fresh desktop takes from saved controls and compile offline; one per source')
    parser.add_argument('--compile', action='store_true', help='allow a local author to compile a recorded range')
    parser.add_argument('--train', action='store_true', help='keep the latest build open for live repairs before download')
    parser.add_argument('--pair', type=Path, help='include this previously built cut in each download')
    parser.add_argument('--quick', action='store_true', help='use a smaller coverage corpus for development')
    args = parser.parse_args()
    if args.source:
        args.source = [path.resolve() for path in args.source]
        if len(args.source) + bool(args.pair) > 2:
            parser.error('Choose at most two games, including --pair')
    if args.retake:
        if args.train or args.play or len(args.retake) != len(args.source or []):
            parser.error('Use one --retake per --source, without --play or --train')
        args.compile = True
    if (args.quick or args.pair or args.train) and not args.compile:
        parser.error('--quick, --pair and --train require --compile')
    if args.gpu and not (args.compile and args.source):
        parser.error('--gpu requires --source and --compile')
    if args.unity_graphics and not (args.trust_unity and args.compile):
        parser.error('--unity-graphics requires --trust-unity and --compile')
    if args.play and (args.compile or len(args.play) != len(args.source or [None])):
        parser.error('Use one --play per source, without --compile')
    if args.retake:
        return retake(args)
    with ExitStack() as stack, ThreadPoolExecutor(max_workers=1) as pool:
        record(stack, args, pool)


if __name__ == '__main__':
    main()
