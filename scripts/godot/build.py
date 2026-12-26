"""Turn a stopped Godot player into a verified, playable native slice."""
import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
from functools import partial
import json
import multiprocessing
from pathlib import Path
import random
import struct
import subprocess
import sys

import blaster
from capture import OUT, SRC, Trace, checkpoint, desktop, identify, train
from survey import probe
import window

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
        tag, _, length, count = struct.unpack_from('<4f', frame, 4)
        words = int(length) if tag == 1234568 else 6 + 15*int(count)
        states.append(struct.unpack_from(f'<{words}I', frame, 4))
    return dict(keys=list(route[:len(states)]), states=states)


def arena_routes(quick):
    seeds = {'score': SCORE, 'coast': [0]*180, 'cross': [18]*10 + [2]*10 + [0]*40 + [9]*90 + [0]*50}
    for i, key in enumerate(DIRECTIONS[1:]):
        seeds[f'wall{i}'] = [key | (16 if (j+7*i) % 34 == 0 else 0) for j in range(190)]
    seeds.update({f'turn{i}': route[:320] for i, route in enumerate(probes(43, 12))})
    routes = [[key | (16 if i % period == 0 else 0) for i in range(TICKS)]
              for key in DIRECTIONS for period in (1, 32, 35, 38, TICKS+1)]
    routes.extend(probes(217, 24 if quick else 384))
    # An opening-only corpus rarely gets past the first few spawns. Sample
    # takeovers across the entire demo, with and without a jump on takeover.
    for at in range(90, TICKS, 360 if quick else 90):
        for key in (*DIRECTIONS, 17, 18, 20, 24):
            moves = [key if i % 35 == 0 else key & 15 for i in range(min(180, TICKS-at))]
            routes.append(SCORE[:at] + moves)
    return seeds, routes


def compile_cut(out, args):
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    wasm = out / 'step.wasm'
    references = {}
    bookmarks = {}

    def fork(route):
        # The bookmark contains both x86 stacks and dirty pages. Never
        # reuse it past even a single input that differs from the demo.
        at = max((n for n in bookmarks if len(route) >= n and route[:n] == demo[:n]), default=0)
        return at, bookmarks.get(at)

    lead = []
    if args.window:
        game = identify(args.source.read_bytes()) if args.source else 'squash'
        tracks = {'score': SCORE} if game == 'squash' else {}
        if game == 'blaster' and args.window[0] == 'tour':
            tracks['tour'] = blaster.tour(args.source)
        lead, demo = window.select(args.window, game, tracks)
    with checkpoint(args.source, lead) as (player, fd, entry, worker, stage):
        fps = stage['game'] == 'blaster'
        if not fps and stage['actions'] != ['move_left', 'move_right', 'move_forward', 'move_back', 'jump']:
            raise ValueError(f"Unexpected action map: {stage['actions']}")
        if args.window:
            control = 'clip'
            stage['origin'] = len(lead)
            seeds, routes = window.branches(game, demo, args.quick)
        elif fps:
            control = 'tour'
            demo = blaster.tour(args.source)
            seeds, routes = blaster.routes(demo, args.quick)
        else:
            control = 'score'
            demo = SCORE
            seeds, routes = arena_routes(args.quick)
        random.Random(41).shuffle(routes)
        (out / 'stage.json').write_text(json.dumps(stage))
        trace = Trace(*entry, None, worker, origin=len(lead))
        run = partial(train, fd, entry, worker, origin=len(lead))
        pending, checks = seeds, routes
        # The parent owns the stopped player. Forked jobs only pread its
        # memory; each runs a separate pair of guest stacks in Unicorn.
        with ProcessPoolExecutor(max_workers=6, mp_context=multiprocessing.get_context('fork')) as pool:
            for iteration in range(16):
                jobs = {}
                for name, route in pending.items():
                    at, mark = fork(route)
                    save = range(90, len(demo), 90) if name == control else ()
                    jobs[pool.submit(run, route, at, mark, save)] = name, at
                for job in as_completed(jobs):
                    name, at = jobs.pop(job)
                    pages, reads, sizes, frames, marks = job.result()
                    if name == control and len(frames) != len(demo):
                        raise ValueError(f'Game ended after {len(frames)} frames, before the selected end')
                    bookmarks.update(marks)
                    trace.merge(pages, reads, sizes)
                    prefix = references[control]['states'][:at] if at else ()
                    references[name] = reference(pending[name], frames, prefix)
                    print(f'{name}: {at}+{len(frames)} frames, {len(trace.sizes)} blocks', flush=True)
                if args.on_demand:
                    break
                report = probe(CHECK, checks, trace=trace, demo=demo)
                if not report[2] and checks is not routes:
                    checks = routes
                    report = probe(CHECK, checks, trace=trace, demo=demo)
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
            trace.lift(wasm)
            if not args.on_demand:
                # Test the stripped build before looking at the x86 traces.
                # Reuse a failing control for repair, but never count it as
                # independent. A numerical difference still fails the build.
                samples = [k[:len(demo)] for k in (blaster.probes if fps else probes)(904, 8)]
                controls = [pool.submit(run, keys) for keys in samples]
                misses = probe(CHECK, samples, wasm=wasm)[2]
                failed = [keys for _, _, keys in misses]
                print(f'{len(failed)}/{len(samples)} independent routes needed repair', flush=True)
                for i, job in enumerate(controls):
                    pages, reads, sizes, frames, _ = job.result()
                    name = f'control-{i}'
                    if samples[i] in failed:
                        trace.merge(pages, reads, sizes)
                        name = f'repair-{i}'
                    references[name] = reference(samples[i], frames)
                if failed:
                    trace.lift(wasm)
        if not args.on_demand:
            if probe(CHECK, routes, wasm=wasm, demo=demo) != report:
                raise ValueError('Stripping the checkpoint changed the probe results')
            print(f'{steps} frames on {len(routes)} routes matched the full-page survey; {wasm.stat().st_size} bytes')
        if args.serve:
            from trainer import serve

            def expand(prefix):
                keys = prefix if fps else [ord(c)-48 for c in prefix]
                if not probe(CHECK, [keys], wasm=wasm)[2]:
                    return None
                # Include the immediate successors of the missed branch,
                # without charging a short input for a 30-second x86 run.
                route = (keys + [0]*90)[:len(demo)]
                at, mark = fork(route)
                pages, reads, sizes, frames, _ = run(route, at, mark)
                return pages, reads, sizes, reference(route, frames, references[control]['states'][:at])

            bundle(out, args.pair, demo)
            serve(args.serve, out, stage['game'], len(demo), None if fps else bytes(range(48, 80)),
                  trace, references, CHECK, expand)
        else:
            fixtures = out / 'references.json'
            fixtures.write_text(json.dumps(references, separators=(',', ':')))
            subprocess.run(['node', CHECK, wasm, fixtures], check=True)
        cpu = reference(demo, desktop(player, demo))
        if cpu != references[control]:
            raise ValueError('The resumed CPU player disagrees with the emulated route')
        print(f'{len(demo)} frames matched the resumed desktop player', flush=True)


def bundle(out, pair=None, demo=None):
    stage = json.loads((out / 'stage.json').read_text())
    game = stage.get('game', 'squash')
    clip = 'origin' in stage
    if demo is None:
        name = 'clip' if clip else 'tour' if game == 'blaster' else 'score'
        demo = json.loads((out / 'references.json').read_text())[name]['keys']
    cut = dict(game=game, ticks=len(demo) if clip else TICKS, stage=stage, demo=demo,
               snapshot=dict(tick=0, inputs=[], dt=1/60))
    if not clip:
        at = 210 if game == 'blaster' else 104
        cut['extra'] = dict(tick=at, inputs=demo[:at])
    bundle_native(out, cut, pair)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--source', type=Path, help='compiled Squash the Creeps or FPS pack')
    parser.add_argument('--out', type=Path, help='private build directory')
    parser.add_argument('--window', nargs=3, metavar=('ROUTE', 'START', 'END'), help='trace just this interval')
    parser.add_argument('--quick', action='store_true', help='smaller coverage corpus for development')
    parser.add_argument('--pair', type=Path, help='directory containing another native cut and step.wasm')
    parser.add_argument('--bundle-only', action='store_true', help='reuse the verified simulation')
    parser.add_argument('--serve', type=int, metavar='PORT', help='keep the checkpoint for live repair on localhost')
    parser.add_argument('--on-demand', action='store_true', help='with --serve, start after the seed routes')
    args = parser.parse_args()
    if args.on_demand and not args.serve:
        parser.error('--on-demand requires --serve')
    if (args.serve or args.window) and args.bundle_only:
        parser.error('--serve and --window require a live capture')
    out = args.out or OUT / ('live' if args.serve else 'quick' if args.quick else 'arena')
    if not args.bundle_only:
        compile_cut(out, args)
    if not args.serve:
        bundle(out, args.pair)
