"""Local authoring server. Its only input is a bounded sequence of buttons."""
from copy import copy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import secrets
import struct
import subprocess
import sys
from threading import Lock
import time
import traceback

from player import pack_native
from survey import probe
import window


def serve(port, out, trace, references, check, expand):
    cut = json.loads((out / 'cut.json').read_bytes())
    name, ticks = cut['game'], cut['ticks']
    token = secrets.token_urlsafe(24)
    tag = f'<meta name="trainer" content="{token}" data-game="{name}">'
    lock = Lock()
    page = out / 'site/index.html'
    wasm = out / 'step.wasm'
    packed = pack_native(wasm)
    fixtures = out / 'references.json'

    def repair(prefix):
        nonlocal trace, packed
        # Another tab may have repaired this path already. Never take an
        # address, instruction, memory patch or filesystem path from a page.
        start = time.monotonic()
        frontier = []
        setup = [] if 'actions' in cut['stage'] else [name, str(len(cut['stage']['frame']))]
        probe(check, [prefix], wasm=wasm, trace=trace, setup=setup, frontier=frontier)
        if not frontier:
            return packed
        (at, _, mark, observed), = frontier
        if len(observed) != at or at != len(prefix)-1:
            raise ValueError('Expected the first missed step at the end of the input')
        # Include immediate successors without tracing a whole recording
        # in response to a single missed turn.
        pages, reads, sizes, reference = expand((prefix + [0]*90)[:ticks], observed, mark)
        reference['resumed'] = at
        if len(reference['states']) < len(prefix):
            raise ValueError('Trace terminated before the requested input')
        # Decode into new dictionaries. A compiler failure or a different
        # outcome on a previously verified route must not poison the union.
        candidate = copy(trace)
        candidate.pages, candidate.reads, candidate.sizes = trace.pages.copy(), trace.reads.copy(), trace.sizes.copy()
        candidate.merge(pages, reads, sizes)
        binary = out / 'candidate.wasm'
        candidate.lift(binary)
        ref = {f'live-{len(references)}': reference}
        tests = out / 'candidate.json'
        tests.write_text(json.dumps(references | ref))
        subprocess.run(['node', check, binary, tests], check=True)
        new = pack_native(binary)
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

    def inputs(prefix):
        if not 0 < len(prefix) <= ticks * 4 or len(prefix) % 4:
            raise ValueError('Invalid input length')
        keys = list(struct.unpack(f'<{len(prefix)//4}I', prefix))
        window.validate(name, keys)
        if cut['stage'].get('button') is False and any(k & 16 for k in keys):
            raise ValueError('No action button')
        return keys

    if port == 'studio':
        # The studio owns the HTTP endpoint. Each compiler keeps its own
        # stopped process and accepts only button words on a private pipe.
        print('studio:ready', flush=True)
        for line in sys.stdin:
            try:
                keys = inputs(bytes.fromhex(line))
            except ValueError:
                print('studio:400', flush=True)
                continue
            try:
                print('studio:' + repair(keys), flush=True)
            except Exception:
                traceback.print_exc()
                print('studio:422', flush=True)
        return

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
            # The studio and trainer accept the same bounded input words.
            # No field addresses guest memory directly.
            length = self.headers.get('Content-Length', '')
            if self.headers.get('Transfer-Encoding') or not length.isascii() or not length.isdigit() or \
                    len(length) > 5 or not 0 < int(length) <= ticks*4 or int(length) % 4:
                return self.send_error(400)
            self.connection.settimeout(10)
            prefix = self.rfile.read(int(length))
            if len(prefix) != int(length):
                return self.send_error(400)
            try:
                keys = inputs(prefix)
            except ValueError:
                return self.send_error(400)
            if not lock.acquire(blocking=False):
                return self.send_error(409)
            try:
                result = repair(keys)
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
