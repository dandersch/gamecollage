"""Package the shared Three.js player without importing either capture tool."""
import base64
import gzip
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

SRC = Path(__file__).resolve().parent


def pack(path):
    return base64.b64encode(gzip.compress(path.read_bytes(), mtime=0)).decode()


def pack_native(path):
    # Both engine builders put scripts/native on the import path. The
    # standalone scene compiler imports this file as unity.player instead.
    if __package__:
        from native.optimism import instrument
    else:
        from optimism import instrument
    with TemporaryDirectory() as tmp:
        guarded = Path(tmp) / 'player.wasm'
        return pack(guarded if instrument(path, guarded) else path)


def package(out, data, entry, wasm, *, template='index.html'):
    deps = SRC.parents[1] / '.cache/unity/deps/node_modules'
    subprocess.run([deps / '.bin/esbuild', SRC / entry, '--bundle', '--format=esm', '--minify',
                    f'--outfile={out}/play.js'], check=True, env=dict(os.environ, NODE_PATH=str(deps)))
    site = out / 'site'
    site.mkdir(exist_ok=True)
    page = (SRC / template).read_text()
    page = page.replace('__BUNDLE__', pack(out / 'play.js'))
    encode = pack_native if entry == 'native-play.mjs' else pack
    page = page.replace('__WASM__', '\n'.join(
        f'<script id="wasm-{name}" type="application/octet-stream">{encode(path)}</script>'
        for name, path in wasm.items()))
    page = page.replace('__CREDITS__', (SRC / 'licenses.txt').read_text())
    page = page.replace('__CUT__', data.replace('<', r'\u003c'))
    (site / 'index.html').write_text(page)
    print(f'{len(page.encode()):,} bytes offline')


def bundle_native(out, cut, other=None):
    (out / 'cut.json').write_text(json.dumps(cut, separators=(',', ':')))
    modules = {cut['game']: out / 'step.wasm'}
    if other:
        second = json.loads((other / 'cut.json').read_text())
        if second['game'] in modules:
            raise ValueError('The two cuts must be from different games')
        modules[second['game']] = other / 'step.wasm'
        cut = [cut, second]
    package(out, json.dumps(cut), 'native-play.mjs', modules)
