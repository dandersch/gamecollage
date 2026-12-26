"""Local authoring server. Its only input is a bounded sequence of buttons."""
from copy import copy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import secrets
import subprocess
from threading import Lock
import time
import traceback

from capture import SRC, run
from player import pack


def serve(port, out, game, ticks, trace, references, train):
    lane = game == 'bowling'
    name = 'bowling' if lane else 'native'
    buttons = b'0123' if lane else b'0123456789:;<=>?'
    token = secrets.token_urlsafe(24)
    tag = f'<meta name="trainer" content="{token}" data-game="{name}">'
    lock = Lock()
    page = out / 'site/index.html'
    wasm = out / 'step.wasm'
    packed = pack(wasm)
    check = ['node', SRC / 'native-check.mjs']
    fixtures = out / 'references.json'
    fixtures.write_text(json.dumps(references))
    run(*check, wasm, fixtures)

    def repair(prefix):
        nonlocal trace, packed
        # Another tab may have repaired this path already. Never take an
        # address, instruction, memory patch or filesystem path from a page.
        missed = subprocess.check_output([*check, wasm, 'throws' if lane else 'train'],
                                         input=json.dumps([prefix]).encode())
        if not json.loads(missed):
            return packed
        start = time.monotonic()
        route = prefix.ljust(ticks, '0')
        pages, data, sizes, states = train(route)
        if len(states) < len(prefix):
            raise ValueError('Trace terminated before the requested input')
        # Decode into new dictionaries. A compiler failure or a different
        # outcome on a previously verified route must not poison the union.
        candidate = copy(trace)
        candidate.pages, candidate.data, candidate.sizes = trace.pages.copy(), trace.data.copy(), trace.sizes.copy()
        candidate.merge(pages, data, sizes)
        binary = out / 'candidate.wasm'
        candidate.lift(binary)
        ref = {f'live-{len(references)}': dict(keys=route[:len(states)], states=states)}
        tests = out / 'candidate.json'
        tests.write_text(json.dumps(references | ref))
        run(*check, binary, tests)
        new = pack(binary)
        html = page.read_text()
        if html.count(packed) != 1:
            raise ValueError('Offline bundle changed during training')
        updated = out / 'candidate.html'
        updated.write_text(html.replace(packed, new))
        binary.replace(wasm)
        tests.replace(fixtures)
        updated.replace(page)
        references.update(ref)
        print(f'Repaired tick {len(prefix)} in {time.monotonic()-start:.2f}s: '
              f'{len(candidate.blocks)-len(trace.blocks)} new blocks', flush=True)
        trace, packed = candidate, new
        return new

    class Handler(BaseHTTPRequestHandler):
        def send(self, mime, body):
            self.send_response(200)
            self.send_header('Content-Type', mime)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path.split('?')[0] not in ('/', '/index.html'):
                return self.send_error(404)
            self.send('text/html; charset=utf-8', page.read_bytes().replace(b'<title>', tag.encode() + b'<title>', 1))

        def do_POST(self):
            if self.path != '/repair' or self.headers.get('X-Checkpoint') != token:
                return self.send_error(403)
            length = self.headers.get('Content-Length', '')
            if self.headers.get('Transfer-Encoding') or not length.isascii() or not length.isdigit() or \
                    len(length) > 4 or not 0 < int(length) <= ticks:
                return self.send_error(400)
            self.connection.settimeout(10)
            prefix = self.rfile.read(int(length))
            if len(prefix) != int(length) or prefix.translate(None, buttons):
                return self.send_error(400)
            if not lock.acquire(blocking=False):
                return self.send_error(409)
            try:
                result = repair(prefix.decode())
            except Exception:
                traceback.print_exc()
                return self.send_error(422)
            finally:
                lock.release()
            self.send('text/plain', result.encode())

    with ThreadingHTTPServer(('127.0.0.1', port), Handler) as server:
        print(f'Listening on port {port} for {name} repairs', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            # Finish an in-flight trace before resuming the native control.
            with lock:
                pass
