"""Lift Unity's native PlayerLoop and compare it with desktop continuations."""
from concurrent.futures import as_completed, ProcessPoolExecutor
import argparse
import base64
from contextlib import contextmanager
from functools import partial
import gzip
from hashlib import sha256
from itertools import product, repeat
import json
import math
import multiprocessing
import os
from pathlib import Path
import random
import re
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import time

from capture import CECIL, OUT, SRC, run, unpack
from player import bundle_native, pack

sys.path.insert(0, str(SRC.parent / 'native'))
from sparse import parked_worker, reader, Trace
from recording import recorder, restore
import survey
import window

sys.path.append(str(SRC.parent / 'slices'))
import bindings

TICKS = 350
POSE_TICKS = (0, 4, 32, 64, 94, 118, 144)
LAST_BURN = 66  # Final safe ignition in the pinned RocketSlam descent.
ROUTES = dict(impact='0'*TICKS, escape='5'*TICKS, reverse='8'*TICKS,
              pickup=':'*68 + '6'*82 + '0'*(TICKS-150), wave='5'*150 + '0'*(TICKS-150),
              giant='5'*150 + '0'*90 + '4'*(TICKS-240),
              powered=':'*75 + '0'*19 + '1'*79 + '6'*57 + '0'*33 + '5'*72 + '8'*15,
              # Alternating directions reaches a rarely taken array growth path.
              reversal='4'*25 + '8'*21 + '5'*4 + '0'*19 + '1'*3 + '0'*3 +
                       '1'*12 + '0'*12 + ':'*12 + '0'*9 + ':'*3 + '0'*27,
              switch='2'*13 + '9'*32 + '4'*64 + '6'*41,
              pivot='1'*48 + '4'*39 + '0'*25 + ':'*38,
              brake='5'*46 + '4'*21 + '8'*41 + '2'*42)


def axes(route):
    for k in (ord(c) - 48 for c in route):
        yield struct.pack('<ff', (k & 1) - (k >> 1 & 1) + (k & 16) // 4, (k >> 2 & 1) - (k >> 3 & 1))


def frames(keys, states):
    for data, row in zip(axes(buttons(keys)), states):
        yield data + struct.pack(f'<{len(row)}I', *row)


def finished(game, frame):
    if game == 'rocket':
        return struct.unpack_from('<f', frame, 18*4)[0] >= 2  # Success or Failure, not Settling
    if game.startswith('unity-'):
        return struct.unpack_from('<f', frame, -5*4)[0] == -1
    return game == 'native' and struct.unpack_from('<f', frame, 12)[0] < -.1


def train(fd, entry, worker, route, words, game, offset=0, resume=None, save=(), *, initial=None):
    trace = Trace(*entry, reader(fd, initial), worker)
    # The island only needs the height during training. Keep the full x86
    # observation for bowling, including frames below the lane in a gutter.
    states = []
    padding = bytes((words or 2) * 4)
    marks = dict.fromkeys(save)
    inputs = (data + padding for data in axes(route[offset:]))
    try:
        for frame in trace.train(inputs, resume=resume, bookmarks=marks):
            if words:
                states.append(struct.unpack_from(f'<{words}I', frame, 8))
            if finished(game, frame):
                break
    except ValueError:
        if not (game.startswith('unity-') and trace.changed_code):
            raise
    if game.startswith('unity-') and trace.changed_code:
        print(f'Code changed at {trace.changed_code:#x} on a {len(route)}-frame route', flush=True)
        raise ColdRoutes(route)
    return trace.pages, trace.reads, trace.sizes, states, marks


def steering_seeds(ticks, tap, pause, pulses):
    shots = {'straight': '0'*ticks}
    for key, opposite, side in [('1', '2', 'right'), ('2', '1', 'left')]:
        shots[side] = ('0'*tap + key).ljust(ticks, '0')
        shots[side+'-hold'] = key*ticks
        shots[side+'-counter'] = (key*3 + '0'*pause + opposite*4).ljust(ticks, '0')
        for start, duration in pulses:
            shots[f'{side}-{start}-{duration}'] = ('0'*start + key*duration).ljust(ticks, '0')
    return shots


def steering(ticks, legacy):
    if legacy:
        # Keep every throw from the old five-beat player as a regression case.
        for choices in product('012', repeat=5):
            yield ('0'*17 + ('0'*15).join(key*2 for key in choices)).ljust(ticks, '0')
    # Vary when the ball starts turning, how long it turns, and whether
    # the player corrects it. Short taps reach more pin contacts than
    # uniformly random holds, which often go straight into the gutter.
    rng = random.Random(41)
    for key, opposite in ('12', '21'):
        for i in range(ticks):
            for duration in range(1, 5):
                yield ('0'*i + key*duration)[:ticks].ljust(ticks, '0')
            yield (key*(i+1)).ljust(ticks, '0')
            route = '0'*i + key*rng.randint(1, 15) + '0'*rng.randrange(35) + opposite*rng.randint(1, 17)
            yield route[:ticks].ljust(ticks, '0')
    for hold in (1, 2, 4, 8, 16, 80):
        for _ in range(200):
            route = ''
            while len(route) < ticks:
                route += '0'*rng.randrange(hold*2) + rng.choice('12')*rng.randint(1, hold)
            yield route[:ticks]
    # Leave time between small corrections, especially near the pins.
    for _ in range(1200):
        route = '0'*rng.randrange(ticks//2)
        while len(route) < ticks:
            route += rng.choice('12')*rng.randint(1, 4) + '0'*rng.randint(2, 35)
        yield route[:ticks]


def buttons(keys):
    return ''.join(chr(48+k) for k in keys)


def movement_seeds(ticks, button):
    directions = dict(neutral=0, right=1, left=2, forward=4, back=8,
                      forwardRight=5, forwardLeft=6, backRight=9, backLeft=10)
    if button:
        directions.update({'action-' + name: key | 16 for name, key in directions.items()})
    shots = {name: buttons([key])*ticks for name, key in directions.items()}
    # Exercise pressing and releasing the action independently of steering.
    third = ticks // 3
    shots['turn'] = buttons([5]*third + [22 if button else 6]*third + [0]*(ticks - 2*third))
    return shots


def movement_checks(shots):
    ticks = len(shots['neutral'])
    keys = [route[0] for name, route in shots.items() if name != 'turn']
    rng = random.Random(41)
    for hold in (1, 5, 15, 40):
        for _ in range(30):
            route = ''
            while len(route) < ticks:
                route += rng.choice(keys) * rng.randint(1, hold)
            yield route[:ticks]


class ColdRoutes(ValueError):
    """Inputs still missing after tracing them at this checkpoint."""


def lift(out, pid, entry, worker, game, shots, words, on_demand=False, origin=0, demo=None, quick=False,
         *, fd=None, initial=None, observations=None, moves=()):
    trace = Trace(*entry, None, worker, origin=origin)
    wasm = out / 'step.wasm'
    names = {route: name for name, route in shots.items()}
    references = {}
    tape = buttons(demo) if demo else ''
    if demo:
        seeds, probes = window.branches(game, demo, quick, action='action-neutral' in shots, moves=moves)
        names = {buttons(route): name for name, route in reversed(seeds.items())}
        routes = sorted(names, key=len, reverse=True)
        approaches = list(map(buttons, probes))
        holds = ()
    elif game == 'rocket':
        routes = list(shots.values())
        ticks = len(shots['burn'])
        # Sweep ignition times and interruptions on both sides of the
        # last viable burn. Test the whole descent, including foot contact.
        approaches = [('0'*n).ljust(ticks, '4') for n in range(121)]
        approaches.extend(('4'*n + '0'*gap)[:ticks].ljust(ticks, '4')
                          for n in [*range(5, 201, 5), *range(225, 651, 25)] for gap in (15, 35, 60, ticks))
        # A brief restart followed by coasting can reach a different
        # contact path from holding or repeatedly pulsing the engine.
        for n in range(500, 650, 5):
            approaches.append(('4'*n + '0'*40 + '4'*12).ljust(ticks, '0'))
        # Vary the cadence as well: short corrections can change how the
        # legs touch down long after the player stops firing.
        rng = random.Random(41)
        for _ in range(256):
            route = '4'*rng.randrange(610)
            for _ in range(3):
                route += '0'*rng.randrange(5, 65) + '4'*rng.randrange(5, 35)
            approaches.append(route[:ticks].ljust(ticks, '0'))
        rng.shuffle(approaches)
        holds = ()
    elif 'neutral' in shots:
        routes = list(shots.values())
        approaches = list(movement_checks(shots))
        holds = ()
    elif shots:
        routes = list(shots.values())
        approaches = list(dict.fromkeys(steering(len(shots['straight']), game == 'bowling')))
        holds = ()
    else:
        routes = [key*TICKS for key in '01245689:'] + [
            ROUTES[k] for k in ('reversal', 'pickup', 'wave', 'powered', 'giant')]
        holds = (5, 14, 30, 50, 80, 120)
        # Graze the rotating trigger, then vary the release into wave two.
        approaches = [':'*turn + '6'*(TICKS-turn) for turn in range(60, 81)]
        approaches.extend('5'*turn + '0'*(240-turn) + roll*(TICKS-240)
                          for turn in range(115, 191) for roll in '048')
    probe = ['node', SRC / 'native-check.mjs', wasm, game]
    failures = []
    # Only the parent opens its own stopped child's memory. Forked workers
    # inherit the read-only descriptor and pread individual faulted pages.
    with open(fd if fd is not None else f'/proc/{pid}/mem', 'rb', closefd=fd is None) as mem, ProcessPoolExecutor(
            max_workers=6, mp_context=multiprocessing.get_context('fork')) as pool:
        run = partial(train, mem.fileno(), entry, worker, initial=initial)
        for _ in range(24):
            cold = []
            jobs = {pool.submit(run, route, words, game): route for route in routes}
            for index, job in enumerate(as_completed(jobs), 1):
                original = jobs.pop(job)
                try:
                    pages, reads, sizes, states, _ = job.result()
                except ColdRoutes:
                    cold.append(original)
                    continue
                name = names.get(original, '')
                if (name == 'clip' or name.startswith('move-')) and len(states) != len(original):
                    raise ValueError(f'Game ended after {len(states)} frames, before the end of {name}')
                if states:
                    route = original[:len(states)]
                    if original == tape and observations is not None:
                        digest = sha256()
                        for frame in frames(demo, states):
                            digest.update(frame)
                        if digest.hexdigest() != observations:
                            raise ValueError('The selected interval diverged from the recorded desktop take')
                        print(f'{len(states)} frames matched the original recording', flush=True)
                    if original in names and names.get(route) != 'clip':
                        names[route] = names[original]
                    references[route] = dict(keys=route, states=states)
                    if index % 12 == 0 or not jobs:
                        print(f'Traced {index}/{len(routes)} routes', flush=True)
                trace.merge(pages, reads, sizes)
            if cold:
                raise ColdRoutes(*cold)
            if demo and not on_demand:
                expanded = set()

                def submit(keys, tick, mark):
                    route = buttons(keys)
                    expanded.add(route)
                    return pool.submit(run, route, words, game, tick, mark)

                setup = [game, str(words + 2)]
                try:
                    report = survey.expand(probe[1], trace, probes, demo, submit, frames, setup)
                except survey.Stalled as error:
                    if 'neutral' in shots:
                        raise ColdRoutes(*map(buttons, error.args[:12])) from None
                    raise
                trace.lift(wasm)
                if survey.probe(probe[1], probes, wasm=wasm, demo=demo, setup=setup) != report:
                    raise ValueError('Stripping the checkpoint changed the probe results')
                break
            trace.lift(wasm)
            print(f'{len(trace.blocks)} blocks, {len(trace.reads)} data pages, {wasm.stat().st_size} bytes', flush=True)
            if on_demand:
                # A Mono call site can still need warming even on a seed.
                # Find that route before the trainer publishes the module.
                if 'neutral' in shots:
                    missing = json.loads(subprocess.check_output(probe, input=json.dumps(list(references)).encode()))
                    if missing:
                        raise ColdRoutes(*(route for _, route in missing))
                break
            # Recheck every failure, even when several hit the same address.
            # Rerun the full corpus once they pass to catch regressions.
            if failures:
                retry = [route for _, route in failures]
                batch = min(100, (len(retry)+5)//6)
                checks = [pool.submit(subprocess.check_output, probe, input=json.dumps(retry[i:i+batch]).encode())
                          for i in range(0, len(retry), batch)]
                failures = [case for check in checks for case in json.loads(check.result())]
            if not failures:
                print(f'Checking {len(approaches) + 500*len(holds)} routes', flush=True)
                checks = [pool.submit(subprocess.check_output, probe + [str(123+i), str(hold), str(TICKS)])
                          for i, hold in enumerate(holds)]
                checks.extend(pool.submit(subprocess.check_output, probe, input=json.dumps(approaches[i:i+50]).encode())
                              for i in range(0, len(approaches), 50))
                failures = [case for check in checks for case in json.loads(check.result())]
            if not failures:
                break
            # Several missing pointers can all trap at address zero. Spread
            # spare workers over the corpus rather than repeatedly picking
            # adjacent tap lengths that exercise the same pointer.
            routes = list(dict.fromkeys(dict(failures).values()))
            batch = 12 if game == 'bowling' or game.startswith('unity-') else 6
            if len(routes) < batch:
                others = list(dict.fromkeys(route for _, route in failures if route not in routes))
                routes.extend(random.Random(41).sample(others, min(batch-len(routes), len(others))))
            if any(route in references for route in routes):
                if 'neutral' in shots:
                    raise ColdRoutes(*routes[:batch])
                raise ValueError('Wasm still misses a traced route')
            print(f'Retraining {len(routes)} of {len(failures)} failed routes', flush=True)
        else:
            raise ValueError('Coverage did not converge')
        if (shots or demo) and not on_demand:
            # Compare routes that did not contribute any x86 blocks. The
            # private memory survey may already have seen their data reads.
            # A Unity verdict can truncate a route before its padded end.
            traced = tuple(references) + (tuple(expanded) if demo else ())
            unused = [route for route in approaches if not route.startswith(traced)]
            sample = random.Random(41).sample(unused, min(len(unused), 8 if demo or game == 'rocket' or 'neutral' in shots else 24))
            traces = pool.map(run, sample, repeat(words), repeat(game))
            for i, (route, (_, _, _, states, _)) in enumerate(zip(sample, traces)):
                route = route[:len(states)]
                names.setdefault(route, f'check-{i}')
                references[route] = dict(keys=route, states=states)
    maps = Path(f'/proc/{pid}/maps').read_text().splitlines()
    for line in maps:
        span, mode, *rest = line.split()
        if 'x' not in mode:
            continue
        lo, hi = (int(v, 16) for v in span.split('-'))
        count = sum(lo <= pc < hi for pc in trace.blocks)
        if count:
            print(f'{Path(rest[-1]).name if len(rest)>3 else "JIT"}: {count} blocks')
    return trace, {names.get(route, f'repair-{i}'): ref for i, (route, ref) in enumerate(references.items())}


def scout(root, cmd, env, lib, out):
    assembly, mode, reader, *keys = (root / 'movement').read_text().splitlines()
    print(f'{assembly}: {mode} {reader}', flush=True)

    def trial(control):
        for name in ('polls', 'motion'):
            (root / name).unlink(missing_ok=True)
        with tempfile.TemporaryDirectory(dir=root) as home:
            run(*cmd, cwd=root, env=dict(env, HOME=home, CUT_SCOUT=control),
                timeout=12, stdout=subprocess.DEVNULL)
        first, last, hz, reads = map(int, (root / 'polls').read_text().split())
        positions = {}
        for line in (root / 'motion').read_text().splitlines():
            tick, body, x, y, z = line.split()
            position = float(x), float(y), float(z)
            if not all(map(math.isfinite, position)):
                raise ValueError(f'Invalid body position at tick {tick}')
            positions[int(tick), int(body)] = position
        return (first, last, hz, reads), positions

    # Scene indices are build data. A menu or a scene without the input
    # component won't run the probe, so bound each attempt independently.
    levels = sorted(int(p.name[5:]) for p in lib.parent.glob('level*') if p.name[5:].isdigit())
    for index in levels or [0]:
        env['CUT_LEVEL'] = str(index)
        try:
            polls, baseline = trial('neutral')
        except (subprocess.TimeoutExpired, subprocess.CalledProcessError, FileNotFoundError) as e:
            print(f'No polling interval in level {index}: {type(e).__name__}', flush=True)
            continue
        break
    else:
        raise ValueError(f'No scene polled the movement reader: {out / "unity.log"}')
    first, last, hz, reads = polls
    result = dict(assembly=assembly, mode=mode, reader=reader, level=index, first=first, last=last, hz=hz, keys=keys)
    responses = result['responses'] = {}
    start = first + hz // 5
    initial = {k for k in baseline if k[0] == start}
    if not initial:
        raise ValueError('No rigid bodies at the start of the control interval')

    def compare(control, reference=baseline):
        observed, sample = trial(control)
        if observed[0] != first or observed[2] != hz:
            raise ValueError('Inconsistent polling interval')
        if initial != {k for k in sample if k[0] == start} or any(
                math.dist(baseline[k], sample[k]) > .001 for k in initial):
            raise ValueError(f'No matching initial bodies for {control}')
        common = reference.keys() & sample.keys()
        distance, tick, body = max((math.dist(reference[t, b], sample[t, b]), t, b) for t, b in common)
        if control == 'neutral' and (observed != polls or distance > .001 or sample.keys() != baseline.keys()):
            raise ValueError('Neutral motion did not repeat')
        responses[control] = dict(distance=distance, tick=tick, body=body)
        print(f'{control}: {distance:.6f} at tick {tick} on body {body}', flush=True)
        return sample

    compare('neutral')
    compare('left')
    compare('right')
    if not keys:
        forward = compare('forward')
        compare('back')
        # Steering a stationary vehicle may do nothing. Isolate the turn
        # by keeping the other axis fixed across both trials.
        if responses['forward']['distance'] > .01 and max(responses[c]['distance'] for c in ('left', 'right')) <= .01:
            compare('forward-left', forward)
            compare('forward-right', forward)
    if reads & 4:
        compare('button')
    if not any(r['distance'] > .01 for r in responses.values()):
        raise ValueError('Polled input did not change rigid-body motion')
    if not keys:
        # The recorder needs a subject before it has any lifted routes.
        # Installation-local instance IDs do not survive a scene reload.
        subject = max(responses.values(), key=lambda r: r['distance'])['body']
        result['subject'] = baseline[start, subject]
    return result


# The recorder can rewind many times in one session. Each new disposable
# player is hash-checked by unpack(), but only the first needs to scout.
discoveries = {}


@contextmanager
def prepared(out, game, source, gpu=False, scout_only=False, *, lead=(), demo=None):
    discover = game.startswith('unity-')
    controls = {}
    if discover:
        (out / 'discovery.json').unlink(missing_ok=True)
        players = [p for p in source.iterdir() if p.is_file() and p.suffix in ('', '.x86_64') and
                   (source / (p.stem + '_Data/Managed/UnityEngine.CoreModule.dll')).is_file()]
        if len(players) != 1 or not (source / 'UnityPlayer.so').is_file():
            raise ValueError('Expected one Linux Mono player with a matching _Data/Managed directory')
        spec = dict(player='player/' + players[0].name, treeSha256=game[6:], seed=41)
    else:
        spec = json.loads((SRC / f'{game}.json').read_text())
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        root = Path(tmp)
        player, lib = unpack(spec, source or OUT / ('linux.zip' if game == 'dont-fall' else f'{game}.zip'), root)
        if discover:
            manifest = lib.parent / 'ScriptingAssemblies.json'
            assemblies = json.loads(manifest.read_bytes())
            candidates = [file for file in lib.glob('*.dll') if file.name in assemblies['names']
                          and not file.name.startswith(('Unity.', 'UnityEngine.', 'System.'))]
            if (lib / 'Probe.dll').exists():
                raise ValueError('The player already contains Probe.dll')
            assemblies['names'].append('Probe.dll')
            assemblies['types'].append(16)
            manifest.write_text(json.dumps(assemblies))
            startup = lib.parent / 'RuntimeInitializeOnLoads.json'
            callbacks = json.loads(startup.read_bytes())
            callbacks['root'].append(dict(assemblyName='Probe', nameSpace='', className='Probe', methodName='Load',
                                          loadTypes=0, isUnityClass=False))
            startup.write_text(json.dumps(callbacks))
        else:
            dll = spec.get('assembly', 'Assembly-CSharp.dll')
            (lib / dll).rename(root / dll)
        run('gcc', '-O2', '-shared', '-fPIC', '-o', root / 'libcheckpoint.so', SRC / 'checkpoint.c')
        world = ['-define:WORLD', f'-r:{lib}/UnityEngine.TerrainModule.dll', SRC / 'World.cs']
        compiler = ['mcs', '-target:library', '-unsafe', '-nostdlib', '-noconfig',
            *(['-define:MEMORY_POSES'] if discover or gpu == 'memory' else []),
            *(['-define:DISCOVER'] if discover else []),
            *(world if game in ('bowling', 'rocket') else []),
            *(['-define:ROCKET', f'-r:{root / dll}', SRC / 'Rocket.cs'] if game == 'rocket' else []),
            *(f'-r:{lib}/{name}.dll' for name in ['mscorlib', 'System', 'UnityEngine.CoreModule',
                                                  'UnityEngine.PhysicsModule', 'UnityEngine.JSONSerializeModule',
                                                  'UnityEngine.AudioModule', 'UnityEngine.ImageConversionModule', 'netstandard']),
            f'-out:{lib}/Probe.dll', SRC / 'Native.cs', SRC / 'Support.cs', SRC / 'Lighting.cs']
        run(*compiler)
        run('mcs', f'-r:{CECIL}', f'-out:{root}/instrument.exe', SRC / 'Instrument.cs')
        run('mono', root / 'instrument.exe', '--discover' if discover else root / dll, lib / 'Probe.dll',
            *(candidates if discover else [*spec['menu'], spec['begin']]), cwd=root)
        log = out / 'unity.log'
        cmd = [player, '-batchmode', '-nographics', '-job-worker-count', '1', '-logFile', log]
        # Select libc's SSE paths instead of machine-dependent AVX memcpy.
        env = dict(HOME=root, XDG_RUNTIME_DIR=root, PATH='/usr/bin:/bin', LD_LIBRARY_PATH=root, CUT_SEED=str(spec['seed']),
                   GLIBC_TUNABLES='glibc.cpu.hwcaps=-AVX512F,-AVX512VL,-AVX2,-AVX,-ERMS,-SSSE3,-AVX_Fast_Unaligned_Load')
        if discover or game in ('bowling', 'rocket'):
            # Unity 6 still initializes X11 input under -nographics.
            env.update(DISPLAY=os.environ['DISPLAY'])
            if 'XAUTHORITY' in os.environ:
                env['XAUTHORITY'] = os.environ['XAUTHORITY']
            env['GLIBC_TUNABLES'] += ',-SSE4_2'
            if discover:
                if game not in discoveries:
                    discoveries[game] = scout(root, cmd, env, lib, out)
                found = discoveries[game]
                env['CUT_LEVEL'] = str(found['level'])
                (out / 'discovery.json').write_text(json.dumps(found, indent=2) + '\n')
                if scout_only:
                    yield found
                    return
                keys = found['keys']
                first, last, hz = found['first'], found['last'], found['hz']
                if hz != 50:
                    raise ValueError('The lifted Unity clock requires a 50 Hz simulation')
                # Let the input phase settle before freezing the loop. Warm
                # through its end and keep a second of follow-through.
                start = first + hz // 5
                info = lib.parent / 'app.info'
                title = info.read_text().strip().split('\n')[-1] if info.exists() else player.stem
                spec['frame'] = start
                if not keys:
                    env['CUT_FRAME'] = str(start)
                    env['GLIBC_TUNABLES'] += ',-FMA,-FMA4,-SSE4_1'
                    # A late action can grow the native heap. Reserve the
                    # arena before the cut instead of mapping pages in play.
                    cmd.extend(['-memorysetup-main-allocator-mimalloc-enabled', '0',
                                '-memorysetup-main-allocator-block-size', '67108864'])
                    compiler.append('-define:VECTOR')
                    ticks = min(last - start, 2*hz)
                    if ticks < hz // 2:
                        raise ValueError('Too few consecutive control frames for movement calibration')
                    button = 'button' in found['responses']
                    # First contact can lazily compile a managed callback.
                    # Exercise all directions before freezing Mono's code.
                    warmup = ','.join(movement_seeds(ticks + hz, button).values())
                    controls = dict(title=title, ticks=ticks, button=button, subject=found['subject'])
                    if not gpu:
                        run(*compiler)
                        yield root, cmd, env, warmup, controls
                        return
                else:
                    if gpu == 'measure':
                        raise ValueError('Measurement requires a movement cut')
                    gpu = 'memory'
                    ticks = last - start + 1 + hz
                    if ticks <= max(POSE_TICKS):
                        raise ValueError('Too few consecutive control frames for pose calibration')
                    warmup = ','.join(key * (((last + hz-1)//hz)*hz - start + 1) for key in '01')
                    print(f'Found {keys}: polled at {first}..{last}; checkpoint {start-1}, {ticks} ticks', flush=True)
                    controls = dict(title=title, keys=keys[:2], ticks=ticks)
                run(*compiler, *world)
            elif game == 'rocket':
                # Keep Unity's allocator from committing pages mid-flight.
                cmd.extend(['-level', '1', '-memorysetup-main-allocator-mimalloc-enabled', '0',
                            '-memorysetup-main-allocator-block-size', '67108864'])
                warmup = '0'*150 + ',' + '4'*spec['ticks'] + ',' + '0'*58 + '4'*700
            else:
                env.update(CUT_SPACE=str(spec['space']), CUT_RESTART=spec['menu'][1])
                warmup = ','.join(key * spec['warmup'] for key in '01')
            env['CUT_FRAME'] = str(spec['frame'])
            # Keep the full presentation loop in a disposable player. Never
            # import its graphics driver or render workers into the CPU cut.
            with tempfile.TemporaryDirectory(dir=root) as home:
                graphics = dict(env, HOME=home, CUT_WORLD=str(spec.get('followTicks', 0)))
                tracer = []
                vector = 'button' in controls
                if vector and demo:
                    graphics.update(CUT_TAPE=buttons(lead) + buttons(demo), CUT_LEAD=str(len(lead)))
                if gpu == 'measure':
                    graphics['CUT_SUMMARY'] = '1'
                elif gpu:
                    frames = ['0']
                    if vector:
                        graphics['CUT_WORLD'] = str((len(demo) if demo else controls['ticks']) - 1)
                    else:
                        samples = POSE_TICKS if gpu == 'memory' else (0,)
                        graphics.update(CUT_GPU=','.join(map(str, samples)), CUT_WORLD=str(max(70, *samples)))
                        frames = [str(i) for i, t in enumerate(sorted((*samples, 70))) if t != 70]
                    tracer = [sys.executable, SRC.parent / 'slices/tracegpu.py', 'capture', '--boundary', 'read',
                              *([] if vector else ['--uniform-samples']), '--frames', ','.join(frames), root / 'gpu', '--']
                run(*tracer, player, '-batchmode', '-force-glcore', '-screen-width', '640', '-screen-height', '400',
                    '-screen-fullscreen', '0', *cmd[3:], cwd=root, stdout=subprocess.DEVNULL, timeout=120,
                    env=graphics)
                if gpu != 'measure':
                    if not (root / 'camera.png').exists():
                        raise ValueError(f'No Unity scene captured: {log}')
                    (root / 'camera.png').replace(out / 'camera.png')
                if tracer:
                    (root / 'gpu/draws.json.gz').replace(out / 'draws.json.gz')
                    (root / 'approach.png').replace(out / 'approach.png')
                if vector or not tracer:
                    (root / 'world.json').replace(out / 'world.json')
                if vector:
                    run(*compiler)
        else:
            warmup = ROUTES['powered'] + ',' + ROUTES['giant']
            with tempfile.TemporaryDirectory(dir=root) as home:
                run('xvfb-run', '-a', 'timeout', '-k', '2', '60', player, '-batchmode', '-force-glcore',
                    '-screen-width', '640', '-screen-height', '400', '-screen-fullscreen', '0', '-job-worker-count', '1',
                    '-logFile', log, cwd=root, stdout=subprocess.DEVNULL,
                    env=dict(env, HOME=home, CUT_LIGHTING=home, CUT_INPUT=ROUTES['wave']))
                if 'Exception:' in log.read_text():
                    raise ValueError(log)
                (out / 'lighting.jsonl').write_bytes((Path(home) / 'lighting.jsonl').read_bytes())
                (root / 'reference.bin').unlink()
        yield root, cmd, env, warmup, controls


@contextmanager
def checkpoint(out, game, source, lead=(), demo=None, record=None, gpu=False, extra_warmups=(), observations=None):
    with prepared(out, game, source, gpu, lead=lead, demo=demo) as (root, cmd, env, warmup, controls):
        log = out / 'unity.log'
        if game.startswith('unity-') and (record or demo):
            if 'button' not in controls:
                raise ValueError('Recording and interval selection require discovered movement controls')
            if not controls['button'] and any(k & 16 for k in [*lead, *(demo or [])]):
                raise ValueError('No action button detected in this game')
            if demo:
                warmup += ',' + buttons(lead) + buttons(demo)
            if record:
                controls['ticks'] = 5400
        if lead:
            (root / 'prefix.bin').write_bytes(b''.join(axes(buttons(lead))))
        retries = [buttons(lead) + route for route in extra_warmups]
        live = dict(env, LD_PRELOAD=root / 'libcheckpoint.so', CUT_WARMUP=','.join([warmup, *retries]))
        if record:
            live['CUT_RECORD'] = '1'
        with subprocess.Popen(cmd, cwd=root, env=live, stdin=record, stdout=subprocess.DEVNULL) as p:
            try:
                # Each warmup can reload the level and regenerate terrain.
                deadline = time.monotonic() + 25 + 2*live['CUT_WARMUP'].count(',')
                while time.monotonic() < deadline:
                    pid, status = os.waitpid(p.pid, os.WNOHANG | os.WUNTRACED)
                    if os.WIFSTOPPED(status):
                        break
                    if pid:
                        raise RuntimeError(f'Player exited early: {log}')
                    time.sleep(.02)
                else:
                    raise TimeoutError(log)
                stage = json.loads((root / 'stage.json').read_text())
                stage.update(controls)
                if 'button' in controls:
                    stage['layout'] = json.loads((root / 'layout.json').read_bytes())
                    subject = stage.pop('subject')
                    if demo or record:
                        distances = [math.dist(subject, [p[k] for k in 'xyz']) for p in stage['bodies']]
                        if distances.count(min(distances)) != 1:
                            raise ValueError('Ambiguous controlled body at the opening checkpoint')
                        stage['player'] = distances.index(min(distances))
                words = len(stage['frame']) - 2
                if demo:
                    stage['origin'] = len(lead)
                    stage['demo'] = demo
                    if observations:
                        stage['recording'] = observations
                    if 'button' in controls:
                        # Private authoring data for --graphics-only, never
                        # required to start the interval in the browser.
                        stage['lead'] = lead
                        stage['ticks'] = len(demo)
                if lead:
                    if game in ('bowling', 'rocket'):
                        stage['initial'] = stage['frame']
                    for i, page in enumerate(window.preroll(root, len(lead))):
                        if finished('native' if game == 'dont-fall' else game, page[:(words+2)*4]):
                            raise ValueError(f'Game ended before the cut at frame {i+1}')
                    stage['frame'] = struct.unpack_from(f'<{words+2}f', page)
                (out / 'stage.json').write_text(json.dumps(stage))
                yield p, root, cmd, env, words
            finally:
                if p.poll() is None:
                    p.kill()


def capture(out, game='dont-fall', port=None, pair=False, on_demand=False, source=None, interval=None, gpu=False,
            extra_warmups=(), quick=False, frozen=None):
    discover = game.startswith('unity-')
    spec = {} if discover else json.loads((SRC / f'{game}.json').read_text())
    shots = {}
    name = 'native' if game == 'dont-fall' else game
    if game == 'rocket':
        ticks = spec['ticks']
        shots = dict(burn='4'*ticks, coast='0'*ticks)
        # Include both sides of the one-tick success/failure boundary.
        for delay in (20, 32, 42, 50, 58, 62, LAST_BURN, LAST_BURN+1, 70, 75):
            shots[f'delay-{delay}'] = ('0'*delay).ljust(ticks, '4')
        # Let go just above the pad after a late ignition. A continuous
        # burn misses the transition back to automatic landing assistance.
        for delay, duration in ((60, 140), (65, 110), (LAST_BURN, 90)):
            shots[f'flare-{delay}'] = ('0'*delay + '4'*duration).ljust(ticks, '0')
    elif game == 'bowling':
        shots = steering_seeds(spec['ticks'], 62, 8, [(0, 1), (0, 3), (0, 5), (17, 2), (55, 4), (70, 10), (90, 20)])
    lead, demo, observations, moves = [], None, None, []
    if interval:
        available = movement_seeds(min(5400, int(interval[2])), True) if discover else shots or ROUTES
        routes = {k: [ord(c)-48 for c in v] for k, v in available.items()}
        lead, demo, observations, moves = window.select(interval, name, routes)
        if not discover and len(lead) + len(demo) > spec.get('ticks', TICKS):
            raise ValueError('Selection exceeds the warmed Unity run')

    def serve_cut(fd, initial=None):
        from trainer import serve

        def expand(keys, prefix, mark):
            route = buttons(keys)
            pages, reads, sizes, states, _ = train(fd, entry, worker, route, words, name, len(prefix), mark, initial=initial)
            states = [row[2:] for row in prefix] + states
            return pages, reads, sizes, dict(keys=route[:len(states)], states=states)

        bundle(out, game, pair, gpu, trace)
        serve(port, out, trace, references, SRC / 'native-check.mjs', expand)

    if frozen:
        stage = frozen['stage']
        words = len(stage['frame']) - 2

        def replay(fd, entry, worker, gap):
            route = buttons(gap)
            _, _, _, states, marks = train(fd, entry, worker, route, words, name, save=[len(gap)])
            return next(axes(route[-1])) + struct.pack(f'<{words}I', *states[-1]), marks[len(gap)]

        entry, worker, initial = restore(frozen, game, lead, observations, replay)
        out.mkdir(mode=0o700, parents=True, exist_ok=True)
        stage.update(origin=len(lead), demo=demo, recording=observations)
        if discover:
            discoveries[game] = frozen['discovery']
            stage.update(lead=lead, ticks=len(demo))
            shots = movement_seeds(len(demo), stage['button'])
        (out / 'stage.json').write_text(json.dumps(stage))
        trace, references = lift(out, frozen['pid'], entry, worker, name, shots, words, on_demand, len(lead),
                                 demo, quick, fd=frozen['fd'], initial=initial, observations=observations, moves=moves)
        verify(out, references)
        if gpu or not discover:
            with prepared(out, game, source, gpu, lead=lead, demo=demo):
                pass
        if port:
            serve_cut(frozen['fd'], initial)
        return
    log = out / 'unity.log'
    with checkpoint(out, game, source, lead, demo, gpu=gpu, extra_warmups=extra_warmups,
                    observations=observations) as (p, root, cmd, env, words):
        if discover:
            stage = json.loads((out / 'stage.json').read_bytes())
            ticks = stage['ticks']
            if 'layout' in stage:
                shots = movement_seeds(ticks, stage['button'])
            else:
                shots = steering_seeds(ticks, ticks//3, ticks//20, list(product((0, ticks//6, ticks//2), (1, 3, 6))))
        entry = [int(v, 16) for v in (root / 'entry').read_text().split()]
        worker = parked_worker(p.pid, 'Job.worker 0')
        trace, references = lift(out, p.pid, entry, worker, name, shots, words if shots or port or demo else 0,
                                 on_demand, len(lead), demo, quick, observations=observations, moves=moves)
        if game == 'rocket' and not demo:
            # A long hold can finish before the cut's time limit. Only
            # offer takeovers up to the actual landing in the demo.
            stage = json.loads((out / 'stage.json').read_text())
            stage['demo'] = [int(k) for k in references['burn']['keys']]
            for delay, verdict in [(LAST_BURN, 2), (LAST_BURN+1, 3)]:
                state = references[f'delay-{delay}']['states'][-1]
                if struct.pack('<I', state[16]) != struct.pack('<f', verdict):
                    raise ValueError(f'Expected the last safe ignition after {LAST_BURN} frames of coasting')
            (out / 'stage.json').write_text(json.dumps(stage))
        if port:
            # A discovered player uses the seed responses to identify its
            # controlled body while bundling the first playable version.
            verify(out, references)
            with open(f'/proc/{p.pid}/mem', 'rb') as mem:
                serve_cut(mem.fileno())
            if port == 'studio':
                return  # The selected observations were verified before training.
        if shots or demo:
            control = references['clip' if demo else 'delay-32' if game == 'rocket' else 'turn' if 'turn' in shots else 'right-counter']
            (root / 'axes.bin').write_bytes(b''.join(axes(control['keys'])))
        p.send_signal(signal.SIGCONT)
        if p.wait(timeout=10):
            raise RuntimeError(log)
        if shots or demo:
            raw = (root / 'desktop.bin').read_bytes()
            actual = [struct.unpack_from(f'<{words}I', raw, i + 8) for i in range(0, len(raw), 4096)]
            if actual != control['states']:
                raise ValueError('Resumed desktop player diverged from the x86 trace')
            print(f'Desktop continuation matched {len(actual)} frames')
        for name, route in ([] if shots or demo else ROUTES.items()):
            with tempfile.TemporaryDirectory(dir=root) as home:
                run(*cmd, cwd=root, env=dict(env, HOME=home, CUT_INPUT=route), timeout=15, stdout=subprocess.DEVNULL)
            result = (root / 'reference.bin').read_bytes()
            states = list(struct.iter_unpack(f'<{words}I', result))
            if not states or len(states) > len(route) or 'Exception:' in log.read_text():
                raise ValueError(log)
            if len(states) < len(route) and struct.unpack_from('<f', result, len(result)-words*4+4)[0] >= -.1:
                raise ValueError('Unexpected end of native recording')
            references[name] = dict(keys=route[:len(states)], states=states)
            (root / 'reference.bin').unlink()
        verify(out, references)


def verify(out, references):
    (out / 'references.json').write_text(json.dumps(references))
    run('node', SRC / 'native-check.mjs', out / 'step.wasm', out / 'references.json')


def cut(out, game, gpu=False):
    stage = json.loads((out / 'stage.json').read_text())
    stage.pop('lead', None)
    if game.startswith('unity-') or game in ('bowling', 'rocket'):
        ticks = stage.pop('ticks') if game.startswith('unity-') else json.loads((SRC / f'{game}.json').read_text())['ticks']
        data = dict(game=game, ticks=ticks, stage=stage, demo=stage.pop('demo', [0]*ticks),
                    snapshot=dict(tick=0, inputs=[], dt=.02))
        vector = 'layout' in stage
        if vector and 'player' not in stage:
            refs = json.loads((out / 'references.json').read_bytes())
            # Actor order can change on scene reload. Identify the controlled
            # body in this checkpoint rather than trusting the scout's index.
            def position(row, i):
                return struct.unpack('<3f', struct.pack('<3I', *row[i:i+3]))

            def response(states, i):
                return max((math.dist(position(a, i), position(b, i))
                            for a, b in zip(refs['neutral']['states'], states)
                            if any(a[i+6:i+10]) and any(b[i+6:i+10])), default=0)

            distance, actor, route = max((response(refs[name]['states'], 12*i), i, name)
                                         for name in movement_seeds(ticks, stage['button'])
                                         for i in range(len(stage['bodies'])))
            if not distance > .01:
                raise ValueError('No controllable body in the lifted interval')
            stage['player'] = actor
            data['demo'] = [ord(k)-48 for k in refs[route]['keys']]
        if vector:
            if not gpu:
                return data
            if not stage.get('view'):
                raise ValueError('Graphics require a simulation built with a live camera')
        elif game.startswith('unity-'):
            gpu = 'memory'
        if gpu == 'memory':
            with gzip.open(out / 'draws.json.gz') as stream:
                payload = json.load(stream)
            refs = json.loads((out / 'references.json').read_bytes())
            routes = [refs['straight']['keys']] + [r['keys'] for name, r in refs.items()
                      if name.startswith(('left', 'right'))]
            stage['rigid'], positions, eye, reversed_keys = bindings.discover_blocks(
                payload, POSE_TICKS, out / 'step.wasm', routes, len(stage['frame']))
            if 'keys' in stage and reversed_keys:
                stage['reversed'] = True
        else:
            # Only the pinned cuts use graphics from before the lead-in.
            initial = stage.pop('initial', stage['frame'])
            count = len(stage['bodies']) if 'bodies' in stage else 1
            positions = [initial[2+12*i:5+12*i] for i in range(count)]
            eye = initial[-12:-9] if vector else initial[-11:-8]
        if game == 'bowling' and len(positions) != 11:
            raise ValueError(f'Expected the ball and ten pins, found {len(positions)} bodies')
        parts = None
        if not gpu or vector:
            world = out / 'world.json'
            capture = json.loads(world.read_bytes())
            if len(capture['bodies']) != len(positions) or not capture['instances']:
                raise ValueError('Graphics and simulation have different scene layouts')
            # Resolve actor identity before the two desktop runs can drift
            # apart. The GPU view must agree with the graphics process; the
            # browser supplies the actual camera and body poses every frame.
            anchors = capture['bodies']
            if vector and capture.get('opening'):
                anchors = capture['opening']
                positions = [[p[k] for k in 'xyz'] for p in stage['bodies']]
                eye = [capture['eye'][k] for k in 'xyz']
            slots = []
            for p in anchors:
                errors = [sum((p[k] - xyz[j])**2 for j, k in enumerate('xyz')) for xyz in positions]
                slot = errors.index(min(errors))
                if slot in slots or errors[slot] > .25**2 or errors.count(errors[slot]) > 1:
                    raise ValueError(f'Cannot bind graphical body at {p} to the simulation')
                slots.append(slot)
            # Terrain draws only cover the opening frustum and LOD. The
            # sampled height field stays valid when the camera moves.
            if not gpu or gpu == 'measure' or capture['terrain']:
                data['world'] = dict(scene=pack(world), slots=slots)
                if vector:
                    data['world']['measured'] = gpu == 'measure'
            else:
                # A child mesh can be rotated and offset from the rigid body.
                # Match its rendered transform and keep the local one for play.
                parts = [(slots[o['body']], o['world'], o['matrix']) for o in capture['instances'] if o['body'] >= 0]
        if 'world' not in data:
            if gpu != 'memory':
                with gzip.open(out / 'draws.json.gz') as stream:
                    payload = json.load(stream)
            try:
                bindings.bind_blocks(payload, positions, eye, parts)
            except ValueError as error:
                if not vector:
                    raise
                print(f'Using GPU buffers instead of draws: {error}')
                data['world'] = dict(scene=pack(world), slots=slots)
            else:
                data['gpu'] = base64.b64encode(gzip.compress(json.dumps(payload, separators=(',', ':')).encode(), mtime=0)).decode()
        if game == 'rocket':
            data['extra'] = dict(tick=LAST_BURN, inputs=[0]*LAST_BURN)
    else:
        lighting, *surfaces = map(json.loads, (out / 'lighting.jsonl').read_text().splitlines())
        lighting['surfaces'] = surfaces
        demo = [ord(key)-48 for key in ROUTES['giant']]
        data = dict(game='native', ticks=TICKS, lighting=lighting, stage=stage, demo=demo,
                    extra=dict(tick=240, inputs=demo[:240]),
                    snapshot=dict(tick=0, inputs=[], dt=.02))
    if 'demo' in stage:
        data['demo'] = stage.pop('demo')
    if 'origin' in stage:
        data['ticks'] = len(data['demo'])
        data.pop('extra', None)
    return data


def desktop(stack, source, prefix, game, images=None, rehearsal=()):
    out = Path(stack.enter_context(tempfile.TemporaryDirectory(dir=OUT)))
    channel, child = socket.socketpair(type=socket.SOCK_SEQPACKET)
    stack.enter_context(channel)
    with child:
        warmups = [buttons(rehearsal)] if rehearsal and game.startswith('unity-') else []
        player, root, _, _, words = stack.enter_context(checkpoint(out, game, source, prefix, record=child,
                                                                  extra_warmups=warmups))
    data = cut(out, game)
    data.pop('demo')
    data.pop('extra', None)
    entry = worker = None
    stage = data['stage']
    if images is not None:
        entry = [int(v, 16) for v in (root / 'entry').read_text().split()]
        worker = parked_worker(player.pid, 'Job.worker 0')
        if game in ('bowling', 'rocket'):
            opening = json.loads((out / 'stage.json').read_bytes())
            stage = dict(stage, initial=opening.get('initial', opening['frame']))
    exchange = recorder(stack, channel, player, images, len(prefix), 'Job.worker 0', entry, worker,
                        game=game, discovery=discoveries.get(game), stage=stage)

    def advance(key, index):
        page = exchange(index, next(axes(buttons([key]))))
        if struct.unpack_from('<4f', page, (words-2)*4) != (index+1,)*4:
            raise ValueError(f'Incomplete Unity frame {index+1}')
        frame = page[:(words+2)*4]
        return frame, finished(data['game'], frame)

    return data, advance


def bundle(out, game='dont-fall', pair=False, gpu=False, trace=None):
    other = OUT / ('native' if game == 'bowling' else 'bowling')
    data = cut(out, game, gpu)
    if trace:
        trace.bind(data['stage'])
    bundle_native(out, data, other if pair else None)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    target = parser.add_mutually_exclusive_group()
    target.add_argument('--game', choices=['dont-fall', 'bowling', 'rocket'], default='dont-fall')
    target.add_argument('--discover', metavar='SHA256', help='run a trusted installed Linux Mono player without a game recipe')
    parser.add_argument('--scout-only', action='store_true', help='verify desktop input and write discovery.json without lifting')
    parser.add_argument('--source', type=Path, help='installed player directory or original release archive')
    parser.add_argument('--out', type=Path, help='private build directory')
    parser.add_argument('--window', nargs=3, metavar=('ROUTE', 'START', 'END'), help='trace just this interval')
    parser.add_argument('--studio-image', type=Path, help=argparse.SUPPRESS)
    parser.add_argument('--quick', action='store_true', help='use a smaller takeover corpus for interval development')
    parser.add_argument('--pair', action='store_true', help='include the other built native Unity cut')
    parser.add_argument('--graphics-only', action='store_true', help='refresh a built Unity 6 cut without retraining')
    graphics = parser.add_mutually_exclusive_group()
    graphics.add_argument('--gpu', action='store_true', help='capture draws and bind live graphics for Bowling or a discovered cut')
    graphics.add_argument('--measure', dest='gpu', action='store_const', const='measure',
                          help='use only primitive bounds and average GPU colors for a discovered movement cut')
    graphics.add_argument('--memory-poses', dest='gpu', action='store_const', const='memory',
                          help='bind Bowling draws directly to Wasm without observing bodies or the camera')
    parser.add_argument('--serve', type=int, metavar='PORT', help='keep the checkpoint for live repair on localhost')
    parser.add_argument('--studio-trainer', dest='serve', action='store_const', const='studio', help=argparse.SUPPRESS)
    parser.add_argument('--on-demand', action='store_true', help='with --serve, start after the seed routes')
    args = parser.parse_args()
    if args.scout_only and args.discover is None:
        parser.error('--scout-only requires --discover')
    if args.on_demand and not args.serve:
        parser.error('--on-demand requires --serve')
    if args.source and not args.source.exists():
        parser.error(f'No installed release at {args.source}')
    game = args.game
    if args.discover is not None:
        if not re.fullmatch('[0-9a-f]{64}', args.discover) or not args.source or not args.source.is_dir():
            parser.error('--discover requires the trusted installation SHA256 and --source DIRECTORY')
        if args.pair or args.gpu == 'memory':
            parser.error('--discover chooses its own pose mode; pair it with scripts/scene.py')
        game = 'unity-' + args.discover
    elif args.gpu and (game != 'bowling' or args.gpu == 'measure'):
        parser.error('--gpu requires Bowling or discovery; --measure requires discovery; --memory-poses requires Bowling')
    if args.gpu == 'memory' and args.window:
        parser.error('--memory-poses needs a complete throw for calibration')
    out = OUT / ('native' if game == 'dont-fall' else game)
    if args.serve:
        out = out.with_name(out.name + '-live')
    if args.out:
        out = args.out.resolve()
    if args.source and args.source.is_dir() and out.is_relative_to(args.source.resolve()):
        parser.error('Build outside the installed release')
    if args.scout_only:
        with prepared(out, game, args.source, args.gpu, scout_only=True):
            print(out / 'discovery.json')
    elif args.graphics_only:
        if game == 'dont-fall' or args.serve or args.window or not (out / 'step.wasm').is_file():
            parser.error('--graphics-only needs a built Unity 6 cut without --serve or --window')
        if json.loads((out / 'cut.json').read_bytes())['game'] != game:
            parser.error('The built cut belongs to another game')
        stage = json.loads((out / 'stage.json').read_bytes())
        if args.discover and 'layout' in stage and not args.gpu:
            parser.error('For a movement cut choose --gpu or --measure with --graphics-only')
        if game == 'bowling' and ('bodies' not in stage) != (args.gpu == 'memory'):
            parser.error('Changing --memory-poses requires rebuilding the simulation')
        with prepared(out, game, args.source, args.gpu, lead=stage.get('lead', ()), demo=stage.get('demo')):
            bundle(out, game, args.pair, args.gpu)
    else:
        warmups = []
        image = json.loads(args.studio_image.read_bytes()) if args.studio_image else None
        for attempt in range(5):
            try:
                capture(out, game, args.serve, args.pair, args.on_demand, args.source, args.window, args.gpu,
                        warmups, args.quick, image if attempt == 0 else None)
                break
            except ColdRoutes as cold:
                # The lifter decodes the frozen pages. Warm newly generated
                # code in the real player, then recheck every route against
                # the new addresses. Bound both restarts and scene reloads.
                extra = [route for route in cold.args if route not in warmups]
                if not extra or attempt == 4 or len(warmups) + len(extra) > 18:
                    raise ValueError('Managed code still changed after warming the input routes') from None
                warmups.extend(extra)
                print(f'Restarting with {len(warmups)} extra warmup routes', flush=True)
        if not args.serve:
            bundle(out, game, args.pair, args.gpu)
