"""Turn a stopped Godot player into a verified, playable native slice."""
import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
from itertools import repeat
import json
import multiprocessing
from pathlib import Path
import random
import struct
import subprocess
import sys

from capture import OUT, SRC, Trace, checkpoint, desktop, train
from survey import probe

sys.path.append(str(SRC.parent / 'unity'))
from player import bundle_native

TICKS = 1800
DIRECTIONS = (0, 1, 2, 4, 5, 6, 8, 9, 10)
CHECK = SRC / 'check.mjs'
SCORE = [16 if i % 35 == 0 else 0 for i in range(TICKS)]


def probes(seed, count):
    # Mix short taps with runs into the boundaries, switches of direction,
    # and jumps when still, moving, airborne or just touching down.
    rng = random.Random(seed)
    for i in range(count):
        mode = i % 6
        hold = rng.randint(1, 5) if mode == 1 else rng.randint(15, 55) if mode else rng.randint(50, 200)
        route = []
        while len(route) < TICKS:
            route.extend([rng.choice(DIRECTIONS)] * rng.randint(1, hold))
            if mode == 3:
                route.extend([0] * rng.randrange(33))
        if mode == 4:
            route = [0] * TICKS
        if mode in (1, 3, 4, 5):
            jump = rng.randrange(30)
            while jump < TICKS:
                route[jump] |= 16
                jump += rng.randint(25, 50) if mode != 5 else rng.randint(4, 24)
        yield route[:TICKS]


def reference(route, frames, prefix=()):
    # Preserve the exact float bits, including negative zeros. Padding and
    # the input word aren't part of the observation.
    states = list(prefix)
    for frame in frames:
        count, = struct.unpack_from('<f', frame, 16)
        states.append(struct.unpack_from(f'<{6+15*int(count)}I', frame, 4))
    return dict(keys=list(route[:len(states)]), states=states)


def compile_cut(out, args):
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    wasm = out / 'step.wasm'
    seeds = {'score': SCORE, 'coast': [0]*180, 'cross': [18]*10 + [2]*10 + [0]*40 + [9]*90 + [0]*50}
    for i, key in enumerate(DIRECTIONS[1:]):
        seeds[f'wall{i}'] = [key | (16 if (j+7*i) % 34 == 0 else 0) for j in range(190)]
    seeds.update({f'turn{i}': route[:320] for i, route in enumerate(probes(43, 12))})
    routes = [[key | (16 if i % period == 0 else 0) for i in range(TICKS)]
              for key in DIRECTIONS for period in (1, 32, 35, 38, TICKS+1)]
    routes.extend(probes(217, 24 if args.quick else 384))
    # An opening-only corpus rarely gets past the first few spawns. Sample
    # takeovers across the entire demo, with and without a jump on takeover.
    for at in range(90, TICKS, 360 if args.quick else 90):
        for key in (*DIRECTIONS, 17, 18, 20, 24):
            moves = [key if i % 35 == 0 else key & 15 for i in range(min(180, TICKS-at))]
            routes.append(SCORE[:at] + moves)
    # Keep the long jump-only cases from all landing on the same worker.
    random.Random(41).shuffle(routes)
    references = {}
    bookmarks = {}

    def fork(route):
        # The bookmark contains both x86 stacks and dirty pages. Never
        # reuse it past even a single input that differs from the demo.
        at = max((n for n in bookmarks if route[:n] == SCORE[:n]), default=0)
        return at, bookmarks.get(at)

    with checkpoint(args.source) as (player, fd, entry, worker, stage):
        if stage['actions'] != ['move_left', 'move_right', 'move_forward', 'move_back', 'jump']:
            raise ValueError(f"Unexpected action map: {stage['actions']}")
        (out / 'stage.json').write_text(json.dumps(stage))
        trace = Trace(*entry, None, worker)
        pending, checks = seeds, routes
        # The parent owns the stopped player. Forked jobs only pread its
        # memory; each runs a separate pair of guest stacks in Unicorn.
        with ProcessPoolExecutor(max_workers=6, mp_context=multiprocessing.get_context('fork')) as pool:
            for iteration in range(16):
                jobs = {}
                for name, route in pending.items():
                    at, mark = fork(route)
                    save = range(90, TICKS, 90) if name == 'score' else ()
                    jobs[pool.submit(train, fd, entry, worker, route, at, mark, save)] = name, at
                for job in as_completed(jobs):
                    name, at = jobs.pop(job)
                    pages, data, sizes, frames, marks = job.result()
                    bookmarks.update(marks)
                    trace.merge(pages, data, sizes)
                    prefix = references['score']['states'][:at] if at else ()
                    references[name] = reference(pending[name], frames, prefix)
                    print(f'{name}: {at}+{len(frames)} frames, {len(trace.sizes)} blocks', flush=True)
                if args.on_demand:
                    break
                report = probe(CHECK, checks, trace=trace, demo=SCORE)
                if not report[2] and checks is not routes:
                    checks = routes
                    report = probe(CHECK, checks, trace=trace, demo=SCORE)
                steps, _, missing = report
                print(f'{steps} frames, {len(missing)}/{len(checks)} routes need x86 expansion', flush=True)
                if not missing:
                    break
                # Prefer the shortest failing prefix per missing address.
                # Run a little past the boundary to include its successors.
                retry = {}
                for address, tick, keys in sorted(missing, key=lambda case: case[1]):
                    retry.setdefault(address, keys[:tick+90])
                pending = {f'expand-{iteration}-{i}': k for i, k in enumerate(retry.values())}
                checks = [k for _, _, k in missing]
            else:
                raise ValueError('Coverage did not converge')
            # Never merge these traces. They independently check that the
            # compiled code can branch on inputs it wasn't trained on.
            samples = [] if args.on_demand else list(probes(904, 8))
            controls = pool.map(train, repeat(fd), repeat(entry), repeat(worker), samples)
            for i, (_, _, _, frames, _) in enumerate(controls):
                references[f'control-{i}'] = reference(samples[i], frames)
        trace.lift(wasm)
        if not args.on_demand:
            if probe(CHECK, routes, wasm=wasm, demo=SCORE) != report:
                raise ValueError('Stripping the checkpoint changed the probe results')
            print(f'{steps} frames on {len(routes)} routes matched the full-page survey; {wasm.stat().st_size} bytes')
        if args.serve:
            from trainer import serve

            def expand(prefix):
                keys = [ord(c)-48 for c in prefix]
                if not probe(CHECK, [keys], wasm=wasm)[2]:
                    return None
                # Include the immediate successors of the missed branch,
                # without charging a short input for a 30-second x86 run.
                route = (keys + [0]*90)[:TICKS]
                at, mark = fork(route)
                pages, data, sizes, frames, _ = train(fd, entry, worker, route, at, mark)
                return pages, data, sizes, reference(route, frames, references['score']['states'][:at])

            bundle(out, args.pair)
            serve(args.serve, out, 'squash', TICKS, bytes(range(48, 80)), trace, references, CHECK, expand)
        else:
            fixtures = out / 'references.json'
            fixtures.write_text(json.dumps(references, separators=(',', ':')))
            subprocess.run(['node', CHECK, wasm, fixtures], check=True)
        cpu = reference(SCORE, desktop(player, bytes(SCORE)))
        if cpu != references['score']:
            raise ValueError('The resumed CPU player disagrees with the emulated route')
        print(f'{len(SCORE)} frames matched the resumed desktop player', flush=True)


def bundle(out, pair=None):
    # A second playable point just before the first stomp, reached by
    # replaying the same three jumps as the desktop control.
    cut = dict(game='squash', ticks=TICKS, stage=json.loads((out / 'stage.json').read_text()), demo=SCORE,
               snapshot=dict(tick=0, inputs=[], dt=1/60), extra=dict(tick=104, inputs=SCORE[:104]))
    bundle_native(out, cut, pair)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--source', type=Path, help='installed Squash the Creeps PCK')
    parser.add_argument('--out', type=Path, help='private build directory')
    parser.add_argument('--quick', action='store_true', help='smaller coverage corpus for development')
    parser.add_argument('--pair', type=Path, help='directory containing another native cut and step.wasm')
    parser.add_argument('--bundle-only', action='store_true', help='reuse the verified simulation')
    parser.add_argument('--serve', type=int, metavar='PORT', help='keep the checkpoint for live repair on localhost')
    parser.add_argument('--on-demand', action='store_true', help='with --serve, start after the seed routes')
    args = parser.parse_args()
    if args.on_demand and not args.serve:
        parser.error('--on-demand requires --serve')
    if args.serve and args.bundle_only:
        parser.error('--serve requires a live capture')
    out = args.out or OUT / ('live' if args.serve else 'quick' if args.quick else 'arena')
    if not args.bundle_only:
        compile_cut(out, args)
    if not args.serve:
        bundle(out, args.pair)
