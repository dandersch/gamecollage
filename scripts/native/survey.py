"""Discover initial reads on alternate inputs without retracing covered code."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory


def probe(check, routes, *, trace=None, wasm=None, workers=6, demo=None):
    # Keep even the instrumented build away from the site directory. Only
    # the authoring checks see full pages, never a browser or a download.
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        if trace is not None:
            wasm = root / 'survey.wasm'
            trace.lift(wasm, survey=True)
            with (root / 'image').open('wb') as image:
                for addr in sorted(trace.pages):
                    image.write(trace.pages[addr])
        count = min(len(routes), workers)

        def run(i):
            command = ['node', check, wasm, 'probe']
            if trace is not None:
                command.extend([root / 'image', root / str(i)])
            cases = routes[i::count]
            batch = json.dumps(dict(routes=cases, demo=demo) if demo else cases).encode()
            return json.loads(subprocess.check_output(command, input=batch))

        with ThreadPoolExecutor(count) as pool:
            results = list(pool.map(run, range(count)))
        if trace is not None:
            for i in range(count):
                trace.collect_reads((root / str(i)).read_bytes())
    return (sum(r['steps'] for r in results), [r['digest'] for r in results],
            [case for r in results for case in r['missing']])
