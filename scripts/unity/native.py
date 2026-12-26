"""Lift Unity's native PlayerLoop and compare it with desktop continuations."""
from concurrent.futures import ProcessPoolExecutor
import argparse
import ctypes
from itertools import product, repeat
import json
import multiprocessing
import os
from pathlib import Path
import signal
import struct
import subprocess
import sys
import tempfile
import time

from capture import CECIL, OUT, SRC, run, unpack
from build import package

sys.path.insert(0, str(SRC.parent / 'native'))
from sparse import SYS_FUTEX, WAIT_PRIVATE, Trace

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


def job_worker(pid):
    # The process is already group-stopped. Read the parked worker's Linux
    # x86-64 user_regs_struct and user_fpregs_struct without running a job.
    task, = [t for t in Path(f'/proc/{pid}/task').iterdir() if (t / 'comm').read_text().strip().lower() == 'job.worker 0']
    tid = int(task.name)
    libc = ctypes.CDLL(None, use_errno=True)

    def ptrace(request, data=None):
        if libc.ptrace(request, tid, 0, data) == -1:
            raise OSError(ctypes.get_errno(), 'Cannot inspect Unity job worker')

    ptrace(16)  # PTRACE_ATTACH
    try:
        os.waitpid(tid, 0)
        regs = (ctypes.c_uint64 * 27)()
        fp = (ctypes.c_uint32 * 128)()
        ptrace(12, regs)  # PTRACE_GETREGS
        ptrace(14, fp)    # PTRACE_GETFPREGS
    finally:
        ptrace(17)  # PTRACE_DETACH
    if (regs[15], regs[13]) != (SYS_FUTEX, WAIT_PRIVATE):
        raise ValueError('Expected a Unity worker asleep in a private futex wait')
    return dict(futex=regs[14], resume=regs[16], r15=regs[0], r14=regs[1], r13=regs[2], r12=regs[3],
                r5=regs[4], r3=regs[5], r4=regs[19], fs=regs[21], mxcsr=fp[6])


def axes(route):
    for k in (ord(c) - 48 for c in route):
        yield struct.pack('<ff', (k & 1) - (k >> 1 & 1), (k >> 2 & 1) - (k >> 3 & 1))


def train(fd, entry, worker, route, words):
    trace = Trace(*entry, lambda addr: os.pread(fd, 4096, addr), worker)
    # The island only needs the height during training. For finite input
    # sets retain independent x86 observations of every reachable throw.
    states = []
    padding = bytes((words or 2) * 4)
    for frame in trace.train(data + padding for data in axes(route)):
        if words:
            states.append(struct.unpack_from(f'<{words}I', frame, 8))
        elif struct.unpack_from('<f', frame, 12)[0] < -.1:
            break
    return trace.pages, trace.data, trace.sizes, states


def throws(spec):
    for choices in product('012', repeat=len(spec['nudges'])):
        keys = ['0'] * spec['ticks']
        for tick, choice in zip(spec['nudges'], choices):
            keys[tick:tick+spec['pulse']] = choice * spec['pulse']
        yield ''.join(choices), ''.join(keys)


def lift(out, root, pid, shots, words):
    entry = [int(v, 16) for v in (root / 'entry').read_text().split()]
    worker = job_worker(pid)
    trace = Trace(*entry, None, worker)
    wasm = out / 'step.wasm'
    references = {}
    routes = list(shots.values()) if shots else [key*TICKS for key in '01245689:'] + [
        ROUTES[k] for k in ('reversal', 'pickup', 'wave', 'powered', 'giant')]
    # Graze either side of the rotating trigger. Ordinary random steering
    # rarely gets close enough to exercise these contact tests.
    approaches = [':'*turn + '6'*(TICKS-turn) for turn in range(60, 81)]
    # Vary the release into wave two and branch at the playable checkpoint.
    # Long random holds rarely both survive and reach the growth potion.
    approaches.extend('5'*turn + '0'*(240-turn) + roll*(TICKS-240)
                      for turn in range(115, 191) for roll in '048')
    probe = ['node', SRC / 'native-check.mjs', wasm, 'train']
    failures = []
    # Only the parent opens its own stopped child's memory. Forked workers
    # inherit the read-only descriptor and pread individual faulted pages.
    with open(f'/proc/{pid}/mem', 'rb') as mem, ProcessPoolExecutor(
            max_workers=6, mp_context=multiprocessing.get_context('fork')) as pool:
        for _ in range(12):
            traces = pool.map(train, repeat(mem.fileno()), repeat(entry), repeat(worker), routes,
                              repeat(words if shots else 0))
            for index, (pages, data, sizes, states) in enumerate(traces):
                if shots:
                    route = routes[index]
                    references[route] = dict(keys=route, states=states)
                    if (index+1) % 12 == 0 or index+1 == len(routes):
                        print(f'Traced {index+1}/{len(routes)} throws', flush=True)
                trace.pages.update(pages)
                for pc, size in sizes.items():
                    trace.sizes[pc] = max(size, trace.sizes.get(pc, 0))
                for addr, page in data.items():
                    # Each partial page contains only original bytes or zeros.
                    previous = trace.data.get(addr, b'')
                    trace.data[addr] = (int.from_bytes(page, 'little') | int.from_bytes(previous, 'little')).to_bytes(4096, 'little')
            trace.lift(wasm)
            print(f'{len(trace.blocks)} blocks, {len(trace.data)} data pages, {wasm.stat().st_size} bytes', flush=True)
            if shots:
                break
            # Recheck every failure, even when several hit the same address.
            # Rerun the full corpus once they pass to catch regressions.
            if failures:
                retry = [route for _, route in failures]
                checks = [pool.submit(subprocess.check_output, probe, input=json.dumps(retry[i:i+100]).encode())
                          for i in range(0, len(retry), 100)]
                failures = [case for check in checks for case in json.loads(check.result())]
            if not failures:
                checks = [pool.submit(subprocess.check_output, probe + [str(123+i), str(hold), str(TICKS)])
                          for i, hold in enumerate((5, 14, 30, 50, 80, 120))]
                checks.extend(pool.submit(subprocess.check_output, probe, input=json.dumps(approaches[i:i+50]).encode())
                              for i in range(0, len(approaches), 50))
                failures = [case for check in checks for case in json.loads(check.result())]
            if not failures:
                break
            # Several missing pointers can all trap at address zero. When
            # few sites remain, fill the worker pool with distinct routes
            # instead of repairing just one of those pointers per build.
            routes = list(dict(failures).values())
            for _, route in failures:
                if len(routes) >= 6:
                    break
                if route not in routes:
                    routes.append(route)
            print(f'Retraining {len(routes)} of {len(failures)} failed routes', flush=True)
        else:
            raise ValueError('Coverage did not converge')
    maps = Path(f'/proc/{pid}/maps').read_text().splitlines()
    for line in maps:
        span, mode, *rest = line.split()
        if 'x' not in mode:
            continue
        lo, hi = (int(v, 16) for v in span.split('-'))
        count = sum(lo <= pc < hi for pc in trace.blocks)
        if count:
            print(f'{Path(rest[-1]).name if len(rest)>3 else "JIT"}: {count} blocks')
    return {name: references[route] for name, route in shots.items()}


def capture(out, game='dont-fall'):
    spec = json.loads((SRC / f'{game}.json').read_text())
    shots = dict(throws(spec)) if 'nudges' in spec else {}
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        root = Path(tmp)
        player, lib = unpack(spec, OUT / ('linux.zip' if game == 'dont-fall' else f'{game}.zip'), root)
        dll = 'Assembly-CSharp.dll'
        (lib / dll).rename(root / dll)
        run('gcc', '-O2', '-shared', '-fPIC', '-o', root / 'libcheckpoint.so', SRC / 'checkpoint.c')
        run('mcs', '-target:library', '-unsafe', '-nostdlib', '-noconfig',
            *(f'-r:{lib}/{name}.dll' for name in ['mscorlib', 'System', 'UnityEngine.CoreModule',
                                                  'UnityEngine.PhysicsModule', 'UnityEngine.JSONSerializeModule',
                                                  'UnityEngine.ImageConversionModule', 'netstandard']),
            f'-out:{lib}/Probe.dll', SRC / 'Native.cs', SRC / 'Support.cs', SRC / 'Lighting.cs')
        run('mcs', f'-r:{CECIL}', f'-out:{root}/instrument.exe', SRC / 'Instrument.cs')
        run('mono', root / 'instrument.exe', root / dll, lib / 'Probe.dll',
            *spec['menu'], spec['begin'])
        log = out / 'unity.log'
        cmd = [player, '-batchmode', '-nographics', '-job-worker-count', '1', '-logFile', log]
        # Select libc's SSE paths instead of machine-dependent AVX memcpy.
        env = dict(HOME=root, XDG_RUNTIME_DIR=root, PATH='/usr/bin:/bin', LD_LIBRARY_PATH=root, CUT_SEED=str(spec['seed']),
                   GLIBC_TUNABLES='glibc.cpu.hwcaps=-AVX512F,-AVX512VL,-AVX2,-AVX,-ERMS,-SSSE3,-AVX_Fast_Unaligned_Load')
        if shots:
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
        with subprocess.Popen(cmd, cwd=root, stdout=subprocess.DEVNULL,
                              env=dict(env, LD_PRELOAD=root / 'libcheckpoint.so', CUT_WARMUP=warmup)) as p:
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
                (out / 'stage.json').write_bytes((root / 'stage.json').read_bytes())
                words = len(json.loads((out / 'stage.json').read_text())['frame']) - 2
                references = lift(out, root, p.pid, shots, words)
                if shots:
                    control = next(iter(references.values()))
                    (root / 'axes.bin').write_bytes(b''.join(axes(control['keys'])))
                p.send_signal(signal.SIGCONT)
                if p.wait(timeout=10):
                    raise RuntimeError(log)
            finally:
                if p.poll() is None:
                    p.kill()
        if shots:
            raw = (root / 'desktop.bin').read_bytes()
            actual = [struct.unpack_from(f'<{words}I', raw, i + 8) for i in range(0, len(raw), 4096)]
            if actual != control['states']:
                raise ValueError('Resumed desktop player diverged from the x86 trace')
            print(f'Desktop continuation matched {len(actual)} frames')
        for name, route in ([] if shots else ROUTES.items()):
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
        data = dict(game=game, ticks=spec['ticks'], nudges=spec['nudges'], pulse=spec['pulse'], stage=stage,
                    snapshot=dict(tick=0, inputs=[], dt=.02))
    else:
        lighting, *surfaces = map(json.loads, (out / 'lighting.jsonl').read_text().splitlines())
        lighting['surfaces'] = surfaces
        inputs = [ord(key)-48 for key in ROUTES['wave'][:240]]
        data = dict(game='native', ticks=TICKS, lighting=lighting, stage=stage,
                    extra=dict(tick=len(inputs), inputs=inputs),
                    snapshot=dict(tick=0, inputs=[], dt=.02))
    return data


def bundle(out, game='dont-fall', pair=False):
    first = cut(out, game)
    modules = {first['game']: out / 'step.wasm'}
    if pair:
        other = 'native' if game == 'bowling' else 'bowling'
        modules[other] = OUT / other / 'step.wasm'
        data = [first, cut(OUT / other, other)]
    else:
        data = first
    package(out, json.dumps(data), 'native-play.mjs', modules)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--game', choices=['dont-fall', 'bowling'], default='dont-fall')
    parser.add_argument('--pair', action='store_true', help='include the other built native Unity cut')
    args = parser.parse_args()
    game = args.game
    out = OUT / ('native' if game == 'dont-fall' else game)
    capture(out, game)
    bundle(out, game, args.pair)
