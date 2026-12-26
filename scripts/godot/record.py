"""Play a trusted pack on the desktop CPU and mark an interval before lifting it."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import select
import signal
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Lock
import time
import traceback

from capture import OUT, SRC, checkpoint, finished
import window

sys.path.append(str(SRC.parent / 'unity'))
from player import package


def compile_take(args, take, progress):
    # The browser selects indices into this server's own recording. It
    # cannot supply a filename, package, command line or even a new input.
    with TemporaryDirectory(dir=OUT) as tmp:
        root = Path(tmp)
        recording = root / 'take.json'
        recording.write_text(json.dumps(take))
        command = [sys.executable, '-Bu', SRC / 'build.py', '--out', root, '--window',
                   recording, str(take['from']), str(take['to'])]
        if args.source:
            command.extend(['--source', args.source])
        if args.trust_pck:
            command = ['xvfb-run', '-a', *command]
            for digest in args.trust_pck:
                command.extend(['--trust-pck', digest])
        if args.pair:
            command.extend(['--pair', args.pair])
        if args.quick:
            command.append('--quick')
        with subprocess.Popen(command, stdout=subprocess.PIPE, text=True) as build:
            for line in build.stdout:
                print(line, end='', flush=True)
                if 'matched the original recording' in line:
                    progress['phase'] = 'Checking alternate inputs'
                elif 'routes need x86 expansion' in line:
                    progress['phase'] = 'Expanding coverage' if not line.split(', ')[1].startswith('0/') else 'Verifying playback'
                elif 'matched the resumed desktop' in line:
                    progress['phase'] = 'Packing offline HTML'
            if build.wait():
                raise RuntimeError('Compilation failed')
        return (root / 'site/index.html').read_bytes()


def record(stack, args, pool):
    source, trusted = args.source, args.trust_pck
    player, *_, stage = stack.enter_context(checkpoint(source, trusted=trusted))
    game = stage['game']
    token = secrets.token_urlsafe(24)
    ticks = 5400
    tape, frames = [], []
    owner = None
    ended = False
    lock = Lock()
    job = None
    progress = {}
    with TemporaryDirectory(dir=OUT) as tmp:
        data = dict(game=game, stage=stage, token=token, ticks=ticks, snapshot=dict(tick=0, dt=1/60))
        data['compiler'] = args.compile
        data['paired'] = bool(args.pair)
        package(Path(tmp), json.dumps(data), '../godot/record.mjs', {})
        html = (Path(tmp) / 'site/index.html').read_bytes()
    player.send_signal(signal.SIGCONT)

    def step(offset, keys, session):
        nonlocal player, ended, owner
        # Seeking only previews local poses. A new branch replays the known
        # prefix on a fresh desktop player before accepting the first key.
        if offset and (owner != session or offset > len(tape) or ended and offset == len(tape)):
            return None
        if offset < len(tape) or player.poll() is not None:
            stack.close()
            player, *_, current = stack.enter_context(checkpoint(source, tape[:offset], trusted))
            pose = current['frame']
            if current['game'] != game or (offset and struct.pack(f'<{len(pose)}f', *pose) != frames[offset-1]):
                raise ValueError('Desktop player diverged during rewind')
            del tape[offset:], frames[offset:]
            player.send_signal(signal.SIGCONT)
            ended = False
        owner = session
        result = bytearray()
        for key in keys:
            player.stdin.write(struct.pack('<I', key))
            player.stdin.flush()
            if not select.select([player.stdout], [], [], 5)[0]:
                raise TimeoutError('Desktop frame')
            page = os.read(player.stdout.fileno(), 4096)
            if len(page) != 4096:
                raise ValueError('Incomplete desktop frame')
            ended = finished(page, len(tape))
            tag, _, size, count = struct.unpack_from('<4f', page, 4)
            words = 6 + 15*int(count) if tag == 1234567 else int(size)
            tape.append(key)
            frames.append(page[4:4+words*4])
            result.extend(frames[-1])
            if ended:
                break
        return result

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
                    body = job.result()
                else:
                    return self.send_error(404)
            self.send('application/octet-stream', body)

        def build(self, session, start, end):
            nonlocal job
            with lock:
                if session != owner or job and not job.done():
                    return self.send_error(409)
                if not 0 <= start < end <= len(tape):
                    return self.send_error(400)
                progress.update(id=secrets.token_hex(8), start=start, end=end, started=time.monotonic(),
                                phase='Tracing desktop code')
                take = {'game':game, 'from':start, 'to':end, 'keys':tape[:end],
                        'observations':sha256(b''.join(frames[start:end])).hexdigest()}
                job = pool.submit(compile_take, args, take, progress)
            self.send('text/plain', b'Building')

        def do_POST(self):
            if self.headers.get('X-Recorder') != token:
                return self.send_error(403)
            length = self.headers.get('Content-Length', '')
            if self.headers.get('Transfer-Encoding') or length not in {str(n) for n in range(12, 57, 4)}:
                return self.send_error(400)
            self.connection.settimeout(10)
            body = self.rfile.read(int(length))
            if len(body) != int(length):
                return self.send_error(400)
            session, offset, *keys = struct.unpack(f'<{len(body)//4}I', body)
            if self.path == '/compile' and args.compile and len(keys) == 1:
                return self.build(session, offset, keys[0])
            if self.path != '/step':
                return self.send_error(404)
            if offset + len(keys) > ticks:
                return self.send_error(400)
            try:
                window.validate(game, keys)
            except ValueError:
                return self.send_error(400)
            with lock:
                try:
                    result = step(offset, keys, session)
                except Exception:
                    traceback.print_exc()
                    stack.close()
                    return self.send_error(422)
            if result is None:
                return self.send_error(409)
            self.send('application/octet-stream', result)

    with ThreadingHTTPServer(('127.0.0.1', args.port), Handler) as server:
        print(f'Recording {game} on port {server.server_port}', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            with lock:
                pass


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, help='compiled Godot pack (defaults to Squash the Creeps)')
    parser.add_argument('--trust-pck', action='append', default=[], metavar='SHA256',
                        help='allow this exact pack to execute as your user; requires xvfb-run -a')
    parser.add_argument('--port', type=int, default=8080)
    parser.add_argument('--compile', action='store_true', help='allow a local author to compile a recorded range')
    parser.add_argument('--pair', type=Path, help='include this previously built cut in each download')
    parser.add_argument('--quick', action='store_true', help='use a smaller coverage corpus for development')
    args = parser.parse_args()
    if (args.quick or args.pair) and not args.compile:
        parser.error('--quick and --pair require --compile')
    with ThreadPoolExecutor(max_workers=1) as pool, ExitStack() as stack:
        record(stack, args, pool)
