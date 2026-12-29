"""Discover initial reads on alternate inputs without retracing covered code."""
import argparse
from base64 import b64decode, b64encode
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import random
import subprocess
from tempfile import TemporaryDirectory


def vary_holds(rng, words, keys, at, end):
    branch = keys[:at]
    while len(branch) < end:
        branch.extend([rng.choice(words)] * rng.randint(4, 45))
    return branch[:end]


def memory_routes(routes, demo):
    # Recombine whole control words, including any packed aim or action
    # bits. Varying the hold time can change a table index without ever
    # reaching new code. Bound the work independently of the corpus size.
    rng = random.Random(11981)
    words = sorted({key for route in routes for key in route})
    seen = set(map(tuple, routes))
    seen.add(tuple(demo))
    samples = []
    for i in range(192):
        at = 0 if i % 3 == 0 else rng.randrange(len(demo))
        route = tuple(vary_holds(rng, words, demo, at, min(len(demo), at+240)))
        if route not in seen:
            seen.add(route)
            samples.append(list(route))
    return samples


def data_routes(samples, discoveries, *, fields=False):
    # Perturb a short hold to revisit a known read. For a skipped field,
    # give the simulation longer to take a different path through the data.
    rng = random.Random(8191 if fields else 1931)
    words = sorted({key for route in samples for key in route})
    seen = set(map(tuple, samples))
    variants = []
    ranked = sorted(discoveries, key=lambda d: -d[2])
    for lead in ((3, 12, 1, 24) if fields else (12, 36, 6, 24)):
        for index, tick, _ in ranked:
            keys = samples[index]
            at = max(0, tick-lead)
            if fields:
                branch = vary_holds(rng, words, keys, at, min(len(keys), tick+96))
            else:
                end = min(tick+1, at+rng.randint(2, 12))
                key = rng.choice(words)
                branch = keys[:at] + [key]*(end-at) + keys[end:tick+25]
            if branch != keys[:len(branch)] and tuple(branch) not in seen:
                seen.add(tuple(branch))
                variants.append(branch)
                if len(variants) == 96:
                    return variants
    return variants


def field_routes(trace, samples, hints):
    from lift import PAGE

    # A conditional load may have been skipped on one route but reached on
    # another. Only perturb inputs near fields still missing after practice.
    gaps = Counter()
    for address, index, tick in hints:
        page = address & -PAGE
        if page in trace.pages and not (trace.reads.get(page, 0) & (255 << (8*(address-page)))):
            gaps[index, tick] += 1
    return data_routes(samples, [(i, tick, n) for (i, tick), n in gaps.items()], fields=True)


def branch_routes(samples, approaches):
    # Compare distances only within one decision: a float threshold and
    # the number of bits set in a mask don't have comparable units.
    ranked = {}
    for best, far, hits in approaches.values():
        gap, index, tick = best
        if gap == far and hits * 8 > len(samples):
            continue  # Common and insensitive to the controls we tried.
        score = (gap / far if gap < far else 1, hits)
        point = index, tick
        if point not in ranked or score < ranked[point]:
            ranked[point] = score

    rng = random.Random(3721)
    words = sorted({key for route in samples for key in route})
    seen = set(map(tuple, samples))
    variants = []
    points = sorted(ranked, key=ranked.get)
    for lead in (3, 12, 0, 24, 1, 36):
        for index, tick in points:
            keys = samples[index]
            at = max(0, tick-lead)
            # Try both a brief change and a sustained new direction. Keep
            # the prefix that reached the comparison, never edit its result.
            end = min(len(keys), tick+96)
            if lead <= 1:
                branch = keys[:at] + [rng.choice(words)] + keys[at+1:end]
            else:
                branch = vary_holds(rng, words, keys, at, end)
            if branch != keys[:end] and tuple(branch) not in seen:
                seen.add(tuple(branch))
                variants.append(branch)
                if len(variants) == 96:
                    break
        if len(variants) == 96:
            break

    # Several comparisons can favor the same input history. Try other
    # histories over similar time spans without dropping any near misses.
    rng = random.Random(613728)
    exploration = []
    for route in variants[-48:]:
        end = len(route)
        eligible = [keys for keys in samples if len(keys) >= end]
        for _ in range(4):
            keys = rng.choice(eligible)
            at = rng.randrange(max(0, end-132), end)  # 36 frames before, 96 after
            branch = vary_holds(rng, words, keys, at, end)
            if branch != keys[:end] and tuple(branch) not in seen:
                seen.add(tuple(branch))
                exploration.append(branch)
                break
    return variants, exploration


def verify_empty_slots(trace, tables, ranges):
    from lift import PAGE

    spans = {}
    for site, base, count, lo, hi in ranges:
        pc, width, masked = tables[site]
        base = int(base)
        if base % width or not 0 <= lo <= hi < count or (masked and count & (count-1)):
            continue
        key = pc, base, count, width
        first, last = spans.get(key, (lo, hi))
        spans[key] = min(first, lo), max(last, hi)

    # Bounds alone don't prove an allocation or the contents of a hole.
    # Check only complete slots between witnessed indices on captured
    # pages. Never copy a nonzero byte or fetch an adjacent page.
    verified = 0
    for (_, base, _, width), (lo, hi) in spans.items():
        empty = bytes(width)
        mask = (1 << (8*width)) - 1
        for index in range(lo+1, hi):
            addr = base + index*width
            page = addr & -PAGE
            offset = addr - page
            if page in trace.pages and trace.pages[page][offset:offset+width] == empty:
                new = (mask << (8*offset)) & ~trace.reads.get(page, 0)
                if new:
                    trace.reads[page] = trace.reads.get(page, 0) | new
                    verified += new.bit_count() // 8
    if verified:
        print(f'Verified {verified} additional zero bytes in bounded lookups', flush=True)


def probe(check, routes, *, trace=None, wasm=None, workers=6, demo=None, setup=(), frontier=None, verify=None,
          harvest=False):
    # Keep even the instrumented build away from the site directory. Only
    # the authoring checks see full pages, never a browser or a download.
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        surveying = wasm is None
        if surveying:
            wasm = root / 'survey.wasm'
            tables = [] if harvest else None
            trace.lift(wasm, survey=True, tables=tables)
        if trace is not None:
            with (root / 'image').open('wb') as image:
                for addr in sorted(trace.pages):
                    image.write(trace.pages[addr])
        count = min(len(routes), workers)

        def run(i, inputs=routes, save=False, profile=False):
            command = ['node', check, wasm, 'probe', *setup]
            if surveying or save:
                command.extend([root / 'image', root / str(i)])
            cases = inputs[i::count]
            batch = dict(routes=cases, demo=demo)
            if profile:
                batch['known'] = str(root / 'known')
                batch['widths'] = [width for _, width, _ in tables]
            if save:
                from sparse import SAVED, STACK
                batch['save'] = dict(stack=STACK, registers=list(SAVED))
            elif verify and inputs is routes:
                batch['verify'] = [verify.get(tuple(keys)) for keys in cases]
            return json.loads(subprocess.check_output(command, input=json.dumps(batch).encode()))

        with ThreadPoolExecutor(count) as pool:
            results = list(pool.map(run, range(count)))
            missing = [case for r in results for case in r['missing']]
            targets, extra, random_stops = [], [], []
            if surveying:
                for i in range(count):
                    trace.collect_reads((root / str(i)).read_bytes())
                if harvest and not missing:
                    # Keep the reads even if an optional route later traps.
                    # Never count these samples in the required comparison.
                    samples = memory_routes(routes, demo)
                    with (root / 'known').open('wb') as known:
                        for addr in sorted(trace.pages):
                            known.write(trace.reads.get(addr, 0).to_bytes(len(trace.pages[addr]), 'little'))
                    discoveries, ranges, hints, approaches = [], [], [], {}
                    jobs = [pool.submit(run, i, samples, profile=True) for i in range(min(count, len(samples)))]
                    for i, job in enumerate(jobs):
                        result = job.result()
                        targets.extend(result['missing'])
                        ranges.extend(result['ranges'])
                        # Undo the worker stride in cases = inputs[i::count].
                        discoveries.extend((j*count+i, tick, n) for j, tick, n in result['discoveries'])
                        hints.extend((int(addr), j*count+i, tick) for addr, j, tick in result['hints'])
                        for site, gap, far, hits, j, tick in result['branches']:
                            point = gap, j*count+i, tick
                            best, high, total = approaches.get(site, (point, far, 0))
                            approaches[site] = min(best, point), max(high, far), total+hits
                        trace.collect_reads((root / str(i)).read_bytes())

                    # All practice rounds share the same x86 repair budget.
                    def practice(variants, stops=extra):
                        jobs = [pool.submit(run, i, variants) for i in range(min(count, len(variants)))]
                        for i, job in enumerate(jobs):
                            stops.extend(job.result()['missing'])
                            trace.collect_reads((root / str(i)).read_bytes())

                    practice(data_routes(samples, discoveries))
                    verify_empty_slots(trace, tables, ranges)
                    if hints:
                        practice(field_routes(trace, samples, hints))
                    if approaches:
                        branches, exploration = branch_routes(samples, approaches)
                        practice(branches)
                        practice(exploration, random_stops)
            if frontier is not None and (missing or targets or extra or random_stops):
                # A trapping step may already have made writes. Replay just
                # the known-good prefix, once per distinct missing address.
                retry = {}
                # Keep the original witnesses: a different route to the
                # same address may read different data after the repair.
                for batch in ([missing] if missing else [targets, extra, random_stops]):
                    hits = Counter(reason for reason, _, _ in batch) if not missing else Counter()
                    for reason, tick, keys in sorted(batch, key=lambda m: (-hits[m[0]], m[1])):
                        retry.setdefault(reason, (tick, keys))
                selected = list(retry.values())
                if not missing:
                    selected = selected[:16]
                prefixes = [keys[:tick] for tick, keys in selected]
                pages = sorted(trace.pages)
                jobs = [pool.submit(run, i, prefixes, save=True) for i in range(min(count, len(prefixes)))]
                for i, job in enumerate(jobs):
                    result = job.result()
                    if result['missing']:
                        raise ValueError('A known-good Wasm prefix failed during replay')
                    for case, mark, prefix in zip(selected[i::count], result['marks'], result['prefixes'], strict=True):
                        active, parked, stack, changed = mark
                        dirty = {pages[int(index)]: b64decode(data) for index, data in changed.items()}
                        saved = list(map(int, active)), list(map(int, parked)), b64decode(stack), dirty
                        frontier.append((*case, saved, prefix))
    return sum(r['steps'] for r in results), [r['digest'] for r in results], missing


class Stalled(ValueError):
    """A route still trapped in a frame already traced on x86."""


def trace_edges(trace, frontier, submit, observations, verify, *, optional=False):
    from unicorn import UcError

    jobs = [(keys, tick, submit(keys[:tick+24], tick, mark)) for tick, keys, mark, _ in frontier]
    count = 0
    for keys, tick, job in jobs:
        try:
            pages, reads, sizes, frames, _ = job.result()
        except (ValueError, RuntimeError, UcError, OSError) as error:
            if not optional:
                raise
            print(f'Skipping optional trace at frame {tick}: {error}', flush=True)
            continue
        trace.merge(pages, reads, sizes)
        # Only the suffix came from x86. Required routes must eventually
        # finish; for a target we only promise the part actually traced.
        if optional:
            keys = keys[:tick+len(frames)]
        expected = verify.setdefault(tuple(keys), {})
        for i, frame in enumerate(observations(keys[tick:], frames), tick):
            expected[i] = b64encode(frame).decode()
            count += 1
    return count


def expand(check, trace, routes, demo, submit, observations, setup=(), *, wasm):
    # Use Wasm for covered prefixes and return to x86 only at a novel
    # edge. Never use a partially executed trapping frame as a checkpoint.
    # Resolve common misses before sending a large corpus down the same
    # cold paths. Always finish with every route on one identical image.
    pending = random.Random(17).sample(routes, 96) if len(routes) > 192 else routes
    verify = {}
    for _ in range(24):
        frontier = []
        report = probe(check, pending, trace=trace, demo=demo, setup=setup, frontier=frontier, verify=verify,
                       harvest=pending is routes)
        steps, _, missing = report
        print(f'{steps} frames, {len(missing)}/{len(pending)} routes need x86 expansion', flush=True)
        if not missing:
            if pending is routes:
                break
            pending = routes
            continue
        stalled = [keys for _, tick, keys in missing if tick in verify.get(tuple(keys), {})]
        if stalled:
            raise Stalled(*stalled)
        count = trace_edges(trace, frontier, submit, observations, verify)
        print(f'Resumed x86 at {len(frontier)} edges for {count} frames', flush=True)
        pending = [keys for _, _, keys in missing]
    else:
        raise ValueError('Coverage did not converge')

    # Stage one bounded pass over gaps seen during harvesting. A cold JIT
    # path or unsupported instruction must not spoil a working release.
    def compile_release(candidate):
        candidate.lift(wasm)
        if probe(check, routes, wasm=wasm, demo=demo, setup=setup) != report:
            raise ValueError('Stripping the checkpoint changed the probe results')

    if frontier:
        candidate = trace.fork()
        targets = {}
        count = trace_edges(candidate, frontier, submit, observations, targets, optional=True)
        if count:
            try:
                compile_release(candidate)
                _, _, stops = probe(check, list(targets), wasm=wasm, demo=demo, setup=setup, verify=targets)
                if not stops:
                    print(f'Covered {len(targets)} targeted gaps, checked {count} x86 frames', flush=True)
                    return candidate, report
                print(f'Discarding optional expansion: {len(stops)} targets still trapped', flush=True)
            except (ValueError, subprocess.CalledProcessError) as error:
                print(f'Discarding optional expansion: {error}', flush=True)
    compile_release(trace)
    return trace, report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Check a finished native slice on independent takeover inputs.')
    parser.add_argument('build', type=Path, help='build directory containing cut.json and step.wasm')
    parser.add_argument('--seed', type=int, default=776032)
    parser.add_argument('--samples', type=int, default=240)
    parser.add_argument('--save-miss', type=Path, help='save the earliest failing input tape for desktop replay')
    parser.add_argument('--test-optimism', type=Path, metavar='SOURCE',
                        help='compare speculative retries with the installed game, without changing the build')
    args = parser.parse_args()
    if args.samples < 1:
        parser.error('Choose at least one sample')
    cut = json.loads((args.build / 'cut.json').read_bytes())
    game, demo, stage = cut['game'], cut.get('demo'), cut['stage']
    if not demo:
        parser.error('Rebundle the build with a demo input tape before surveying takeovers')
    if args.save_miss and stage.get('origin') and not stage.get('recording'):
        parser.error('A later cut needs the digest of a marked recording to identify the checkpoint')
    if args.test_optimism:
        if stage.get('origin') or cut['snapshot']['tick'] or game == 'bowling' or game.startswith('world-'):
            parser.error('Use an opening cut of a pinned Godot pack, RocketSlam or Don’t Fall')
        if game in ('native', 'rocket'):
            if not (args.test_optimism / 'UnityPlayer.so').is_file():
                parser.error('Supply the installed Unity game directory')
        elif not args.test_optimism.is_file():
            parser.error('Supply the original Godot PCK file')
    godot = 'actions' in stage
    pointer = game == 'blaster' or stage.get('firstPerson')
    jump = godot and stage['actions'][4]
    sprint = godot and len(stage['actions']) > 5 and stage['actions'][5]
    directions = {'bowling': (0, 1, 2), 'rocket': (0, 4)}.get(game, (1, 2, 4, 5, 6, 8, 9, 10, 0, 4, 4))
    rng = random.Random(args.seed)
    routes, openings = [], []
    for i in range(args.samples):
        # Compare fresh starts with takeovers in later parts of the level.
        at = 0 if i % 4 == 0 or len(demo) <= 20 else rng.randrange(len(demo)-20)
        keys = demo[:at]
        end = min(len(demo), at + 240)
        while len(keys) < end:
            key = rng.choice(directions)
            if (game == 'blaster' or sprint) and rng.random() < .65:
                key |= 32
            if game == 'blaster' and rng.random() < .12:
                key |= 64
            if pointer and rng.random() < .8:
                key |= (rng.randint(-28, 28) & 4095) << 8 | (rng.randint(-13, 13) & 4095) << 20
            if jump and rng.random() < .35:
                key |= 16
            if stage.get('button') and rng.random() < .5:
                key |= 16
            # Movement, aim and fire can be held. Jump and swap are taps.
            keys.append(key)
            keys.extend([key if stage.get('button') else key & ~(16 | 64)] * rng.randint(4, 40))
        if not at:
            openings.append(len(routes))
        routes.append(keys[:end])
    check = Path(__file__).resolve().parents[1] / ('godot/check.mjs' if godot else 'unity/native-check.mjs')
    steps, _, misses = probe(check, routes, wasm=args.build / 'step.wasm', demo=demo)
    failed = {tuple(keys) for _, _, keys in misses}
    initial = sum(tuple(routes[i]) in failed for i in openings)
    count = len(openings)
    split = f'{initial}/{count} from opening'
    if count < len(routes):
        split += f', {len(misses)-initial}/{len(routes)-count} after takeover'
    print(f'{game}: {len(misses)}/{len(routes)} samples trapped over {steps} simulated steps '
          f'({split})')
    if misses:
        errors = Counter(message for message, _, _ in misses)
        for message, frequency in errors.most_common(3):
            print(f'{message} ({frequency}×)')
        message, tick, keys = min(misses, key=lambda miss: miss[1])
        print(f'First miss on input {tick+1}: {message}')
        if args.save_miss:
            move = dict(game=game, keys=keys[:tick+1])
            if stage.get('recording'):
                move.update(origin=stage['origin'], recording=stage['recording'])
            if not stage.get('origin'):
                move.update({'from':max(0, tick+1 - round(2/cut['snapshot']['dt'])), 'to':tick+1})
            with args.save_miss.open('x') as output:
                json.dump(move, output)
        if args.test_optimism:
            from optimism import compare
            compare(args.build, args.test_optimism.resolve(), game, misses)
        raise SystemExit(1)
