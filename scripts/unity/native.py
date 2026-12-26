"""Lift Unity's native PlayerLoop and compare it with desktop continuations."""
from concurrent.futures import ProcessPoolExecutor
import argparse
from contextlib import contextmanager
from hashlib import sha256
from itertools import product, repeat
import json
import multiprocessing
import os
from pathlib import Path
import random
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import time

from capture import CECIL, OUT, SRC, run, unpack
from player import bundle_native

sys.path.insert(0, str(SRC.parent / 'native'))
from sparse import parked_worker, Trace
import window

TICKS = 350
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
        yield struct.pack('<ff', (k & 1) - (k >> 1 & 1), (k >> 2 & 1) - (k >> 3 & 1))


def train(fd, entry, worker, route, words, stop_on_fall=False):
    trace = Trace(*entry, lambda addr: os.pread(fd, 4096, addr), worker)
    # The island only needs the height during training. Keep the full x86
    # observation for bowling, including frames below the lane in a gutter.
    states = []
    padding = bytes((words or 2) * 4)
    for frame in trace.train(data + padding for data in axes(route)):
        if words:
            states.append(struct.unpack_from(f'<{words}I', frame, 8))
        if (stop_on_fall or not words) and struct.unpack_from('<f', frame, 12)[0] < -.1:
            break
    return trace.pages, trace.reads, trace.sizes, states


def throws(ticks):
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


def lift(out, pid, entry, worker, shots, words, on_demand=False, origin=0, demo=None):
    trace = Trace(*entry, None, worker, origin=origin)
    wasm = out / 'step.wasm'
    names = {route: name for name, route in shots.items()}
    references = {}
    if demo:
        seeds, checks = window.branches('bowling' if shots else 'native', demo)
        names = {buttons(route): name for name, route in reversed(seeds.items())}
        routes = list(names)
        approaches = list(map(buttons, checks))
        holds = ()
    elif shots:
        routes = list(shots.values())
        approaches = list(dict.fromkeys(throws(len(shots['straight']))))
        holds = ()
    else:
        routes = [key*TICKS for key in '01245689:'] + [
            ROUTES[k] for k in ('reversal', 'pickup', 'wave', 'powered', 'giant')]
        holds = (5, 14, 30, 50, 80, 120)
        # Graze the rotating trigger, then vary the release into wave two.
        approaches = [':'*turn + '6'*(TICKS-turn) for turn in range(60, 81)]
        approaches.extend('5'*turn + '0'*(240-turn) + roll*(TICKS-240)
                          for turn in range(115, 191) for roll in '048')
    probe = ['node', SRC / 'native-check.mjs', wasm, 'throws' if shots else 'train']
    failures = []
    # Only the parent opens its own stopped child's memory. Forked workers
    # inherit the read-only descriptor and pread individual faulted pages.
    with open(f'/proc/{pid}/mem', 'rb') as mem, ProcessPoolExecutor(
            max_workers=6, mp_context=multiprocessing.get_context('fork')) as pool:
        for _ in range(24):
            traces = pool.map(train, repeat(mem.fileno()), repeat(entry), repeat(worker), routes,
                              repeat(words), repeat(not shots))
            for index, (pages, reads, sizes, states) in enumerate(traces):
                if states:
                    route = routes[index][:len(states)]
                    if names.get(routes[index]) == 'clip' and len(route) != len(demo):
                        raise ValueError(f'Game ended after {len(route)} frames, before the selected end')
                    references[route] = dict(keys=route, states=states)
                    if (index+1) % 12 == 0 or index+1 == len(routes):
                        print(f'Traced {index+1}/{len(routes)} routes', flush=True)
                trace.merge(pages, reads, sizes)
            trace.lift(wasm)
            print(f'{len(trace.blocks)} blocks, {len(trace.reads)} data pages, {wasm.stat().st_size} bytes', flush=True)
            if on_demand:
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
            routes = list(dict(failures).values())
            batch = 12 if shots else 6
            if len(routes) < batch:
                others = [route for _, route in failures if route not in routes]
                routes.extend(random.Random(41).sample(others, min(batch-len(routes), len(others))))
            if any(route in references for route in routes):
                raise ValueError('Wasm still misses a traced throw')
            print(f'Retraining {len(routes)} of {len(failures)} failed routes', flush=True)
        else:
            raise ValueError('Coverage did not converge')
        if (shots or demo) and not on_demand:
            # Compare a sample that contributed no code or data.
            unused = [route for route in approaches if route not in references]
            sample = random.Random(41).sample(unused, min(len(unused), 8 if demo else 24))
            traces = pool.map(train, repeat(mem.fileno()), repeat(entry), repeat(worker), sample,
                              repeat(words), repeat(not shots))
            for i, (route, (_, _, _, states)) in enumerate(zip(sample, traces)):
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


@contextmanager
def checkpoint(out, game, source, lead=(), demo=None, record=None):
    spec = json.loads((SRC / f'{game}.json').read_text())
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        root = Path(tmp)
        player, lib = unpack(spec, source or OUT / ('linux.zip' if game == 'dont-fall' else f'{game}.zip'), root)
        dll = 'Assembly-CSharp.dll'
        (lib / dll).rename(root / dll)
        run('gcc', '-O2', '-shared', '-fPIC', '-o', root / 'libcheckpoint.so', SRC / 'checkpoint.c')
        run('mcs', '-target:library', '-unsafe', '-nostdlib', '-noconfig',
            *(f'-r:{lib}/{name}.dll' for name in ['mscorlib', 'System', 'UnityEngine.CoreModule',
                                                  'UnityEngine.PhysicsModule', 'UnityEngine.JSONSerializeModule',
                                                  'UnityEngine.AudioModule', 'UnityEngine.ImageConversionModule', 'netstandard']),
            f'-out:{lib}/Probe.dll', SRC / 'Native.cs', SRC / 'Support.cs', SRC / 'Lighting.cs')
        run('mcs', f'-r:{CECIL}', f'-out:{root}/instrument.exe', SRC / 'Instrument.cs')
        run('mono', root / 'instrument.exe', root / dll, lib / 'Probe.dll',
            *spec['menu'], spec['begin'])
        log = out / 'unity.log'
        cmd = [player, '-batchmode', '-nographics', '-job-worker-count', '1', '-logFile', log]
        # Select libc's SSE paths instead of machine-dependent AVX memcpy.
        env = dict(HOME=root, XDG_RUNTIME_DIR=root, PATH='/usr/bin:/bin', LD_LIBRARY_PATH=root, CUT_SEED=str(spec['seed']),
                   GLIBC_TUNABLES='glibc.cpu.hwcaps=-AVX512F,-AVX512VL,-AVX2,-AVX,-ERMS,-SSSE3,-AVX_Fast_Unaligned_Load')
        if game == 'bowling':
            # Unity 6 still initializes X11 input under -nographics.
            env.update(DISPLAY=os.environ['DISPLAY'], CUT_SPACE=str(spec['space']), CUT_FRAME=str(spec['frame']),
                       CUT_RESTART=spec['menu'][1])
            if 'XAUTHORITY' in os.environ:
                env['XAUTHORITY'] = os.environ['XAUTHORITY']
            env['GLIBC_TUNABLES'] += ',-SSE4_2'
            warmup = ','.join(key * spec['warmup'] for key in '01')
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
        if lead:
            (root / 'prefix.bin').write_bytes(b''.join(axes(buttons(lead))))
        live = dict(env, LD_PRELOAD=root / 'libcheckpoint.so', CUT_WARMUP=warmup)
        if record:
            live['CUT_RECORD'] = '1'
        with subprocess.Popen(cmd, cwd=root, env=live, stdin=record, stdout=subprocess.DEVNULL) as p:
            try:
                deadline = time.monotonic() + 12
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
                words = len(stage['frame']) - 2
                if demo:
                    stage['origin'] = len(lead)
                    stage['demo'] = demo
                if lead:
                    for i, page in enumerate(window.preroll(root, len(lead))):
                        if game != 'bowling' and struct.unpack_from('<f', page, 12)[0] < -.1:
                            raise ValueError(f'Game ended before the cut at frame {i+1}')
                    stage['frame'] = struct.unpack_from(f'<{words+2}f', page)
                (out / 'stage.json').write_text(json.dumps(stage))
                yield p, root, cmd, env, words
            finally:
                if p.poll() is None:
                    p.kill()


def capture(out, game='dont-fall', port=None, pair=False, on_demand=False, source=None, interval=None):
    spec = json.loads((SRC / f'{game}.json').read_text())
    shots = {}
    if game == 'bowling':
        ticks = spec['ticks']
        shots['straight'] = '0'*ticks
        for key, opposite, side in [('1', '2', 'right'), ('2', '1', 'left')]:
            shots[side] = ('0'*62 + key).ljust(ticks, '0')
            shots[side+'-hold'] = key*ticks
            shots[side+'-counter'] = (key*3 + '0'*8 + opposite*4).ljust(ticks, '0')
            for start, duration in [(0, 1), (0, 3), (0, 5), (17, 2), (55, 4), (70, 10), (90, 20)]:
                shots[f'{side}-{start}-{duration}'] = ('0'*start + key*duration).ljust(ticks, '0')
    lead, demo, observations = [], None, None
    if interval:
        routes = {k: [ord(c)-48 for c in v] for k, v in (shots or ROUTES).items()}
        lead, demo, observations = window.select(interval, 'bowling' if shots else 'native', routes)
        if len(lead) + len(demo) > spec.get('ticks', TICKS):
            raise ValueError('Selection exceeds the warmed Unity run')
    log = out / 'unity.log'
    with checkpoint(out, game, source, lead, demo) as (p, root, cmd, env, words):
        entry = [int(v, 16) for v in (root / 'entry').read_text().split()]
        worker = parked_worker(p.pid, 'Job.worker 0')
        trace, references = lift(out, p.pid, entry, worker, shots, words if shots or port or demo else 0,
                                 on_demand, len(lead), demo)
        if port:
            from trainer import serve
            bundle(out, game, pair)
            check = SRC / 'native-check.mjs'
            ticks = len(demo) if demo else spec.get('ticks', TICKS)
            with open(f'/proc/{p.pid}/mem', 'rb') as mem:
                def expand(prefix):
                    command = ['node', check, out / 'step.wasm', 'throws' if shots else 'train']
                    if not json.loads(subprocess.check_output(command, input=json.dumps([prefix]).encode())):
                        return None
                    route = prefix.ljust(ticks, '0')
                    pages, reads, sizes, states = train(mem.fileno(), entry, worker, route, words, not shots)
                    return pages, reads, sizes, dict(keys=route[:len(states)], states=states)

                serve(port, out, 'bowling' if shots else 'native', ticks, bytes(range(48, 52 if shots else 64)),
                      trace, references, check, expand)
        if shots or demo:
            control = references['clip' if demo else 'right-counter']
            (root / 'axes.bin').write_bytes(b''.join(axes(control['keys'])))
        p.send_signal(signal.SIGCONT)
        if p.wait(timeout=10):
            raise RuntimeError(log)
        if shots or demo:
            raw = (root / 'desktop.bin').read_bytes()
            actual = [struct.unpack_from(f'<{words}I', raw, i + 8) for i in range(0, len(raw), 4096)]
            if actual != control['states']:
                raise ValueError('Resumed desktop player diverged from the x86 trace')
            if observations is not None:
                digest = sha256()
                for i in range(0, len(raw), 4096):
                    digest.update(raw[i:i+(words+2)*4])
                if digest.hexdigest() != observations:
                    raise ValueError('The selected interval diverged from the recorded desktop take')
                print(f'{len(actual)} frames matched the original recording')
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
        (out / 'references.json').write_text(json.dumps(references))
        run('node', SRC / 'native-check.mjs', out / 'step.wasm', out / 'references.json')


def cut(out, game):
    stage = json.loads((out / 'stage.json').read_text())
    if game == 'bowling':
        spec = json.loads((SRC / 'bowling.json').read_text())
        if len(stage['bodies']) != 11:
            raise ValueError('Expected the ball and ten pins')
        data = dict(game=game, ticks=spec['ticks'], stage=stage, demo=[0]*spec['ticks'],
                    snapshot=dict(tick=0, inputs=[], dt=.02))
    else:
        lighting, *surfaces = map(json.loads, (out / 'lighting.jsonl').read_text().splitlines())
        lighting['surfaces'] = surfaces
        demo = [ord(key)-48 for key in ROUTES['giant']]
        data = dict(game='native', ticks=TICKS, lighting=lighting, stage=stage, demo=demo,
                    extra=dict(tick=240, inputs=demo[:240]),
                    snapshot=dict(tick=0, inputs=[], dt=.02))
    if 'origin' in stage:
        data['demo'] = stage.pop('demo')
        data['ticks'] = len(data['demo'])
        data.pop('extra', None)
    return data


def desktop(stack, source, prefix, game):
    out = Path(stack.enter_context(tempfile.TemporaryDirectory(dir=OUT)))
    channel, child = socket.socketpair(type=socket.SOCK_SEQPACKET)
    stack.enter_context(channel)
    channel.settimeout(5)
    with child:
        player, *_, words = stack.enter_context(checkpoint(out, game, source, prefix, record=child))
    data = cut(out, game)
    data.pop('demo')
    data.pop('extra', None)
    player.send_signal(signal.SIGCONT)

    def advance(key, index):
        channel.sendall(next(axes(buttons([key]))))
        page = channel.recv(4096)
        if len(page) != 4096 or struct.unpack_from('<4f', page, (words-2)*4) != (index+1,)*4:
            raise ValueError(f'Incomplete Unity frame {index+1}')
        fallen = game != 'bowling' and struct.unpack_from('<f', page, 12)[0] < -.1
        return page[:(words+2)*4], fallen

    return data, advance


def bundle(out, game='dont-fall', pair=False):
    other = OUT / ('native' if game == 'bowling' else 'bowling')
    bundle_native(out, cut(out, game), other if pair else None)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--game', choices=['dont-fall', 'bowling'], default='dont-fall')
    parser.add_argument('--source', type=Path, help='installed player directory or original release archive')
    parser.add_argument('--out', type=Path, help='private build directory')
    parser.add_argument('--window', nargs=3, metavar=('ROUTE', 'START', 'END'), help='trace just this interval')
    parser.add_argument('--pair', action='store_true', help='include the other built native Unity cut')
    parser.add_argument('--serve', type=int, metavar='PORT', help='keep the checkpoint for live repair on localhost')
    parser.add_argument('--on-demand', action='store_true', help='with --serve, start after the seed routes')
    args = parser.parse_args()
    if args.on_demand and not args.serve:
        parser.error('--on-demand requires --serve')
    if args.source and not args.source.exists():
        parser.error(f'No installed release at {args.source}')
    game = args.game
    out = OUT / ('native' if game == 'dont-fall' else game)
    if args.serve:
        out = out.with_name(out.name + '-live')
    if args.out:
        out = args.out.resolve()
    if args.source and args.source.is_dir() and out.is_relative_to(args.source.resolve()):
        parser.error('Build outside the installed release')
    capture(out, game, args.serve, args.pair, args.on_demand, args.source, args.window)
    bundle(out, game, args.pair)
