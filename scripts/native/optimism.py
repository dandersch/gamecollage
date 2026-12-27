"""Add opt-in guesses to a stripped slice and measure them against desktop runs."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import json
from pathlib import Path
import re
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory


def instrument(wasm, output):
    # Work on the exact release that trapped, not a new capture with different
    # addresses or coverage. Match only sparse.py's cold stubs and bitmap test.
    wat = subprocess.check_output(['wasm2wat', '--enable-tail-call', wasm], text=True)
    cold = dict(re.findall(r'  \(func \(;(\d+);\) \(type 0\)\s+i64.const (\d+)\s+call 0\s+unreachable\)', wat))
    if '(import "host" "miss" (func (;0;)' not in wat:
        raise ValueError('Expected a stripped sparse module with cold blocks')

    def branch(match):
        taken, fall = match.groups()
        if (taken in cold) == (fall in cold):
            return match[0]
        # A missing taken edge can fall through like a NOP. A missing
        # fall-through instead requires forcing the jump. Count separately.
        if taken in cold:
            return f'if i64.const {cold[taken]} i32.const 1 call $guess end return_call {fall})'
        return f'if return_call {taken} end i64.const {cold[fall]} i32.const 2 call $guess return_call {taken})'

    wat = re.sub(r'\bif  ;; label = @1\s+return_call (\d+)\s+end\s+return_call (\d+)\)', branch, wat)
    # Absent bytes in the stripped image are already zero. Leave address
    # translation, indirect calls, the block budget and syscall checks alone.
    wat, reads = re.subn(r'(i32\.load\s+i32\.and\s+i32\.ne\s+if  ;; label = @2\s+local\.get 0\s+)call 0\s+unreachable',
                          r'\1i32.const 4 call $guess', wat)
    if reads != 1:
        # Older slices lack the byte-validity guard. Keep them strict.
        return False
    wat = wat.rstrip()[:-1] + '''
      (global $allowance (export "allowance") (mut i32) (i32.const 0))
      (global $first (export "first") (mut i64) (i64.const 0))
      (global $used (export "used") (mut i32) (i32.const 0))
      (func $guess (param $address i64) (param $kind i32)
        (if (i32.le_s (global.get $allowance) (i32.const 0)) (then (call 0 (local.get $address)) unreachable))
        (global.set $allowance (i32.sub (global.get $allowance) (i32.const 1)))
        (if (i32.eqz (global.get $used)) (then (global.set $first (local.get $address))))
        (global.set $used (i32.or (global.get $used) (local.get $kind)))))'''
    subprocess.run(['wat2wasm', '--enable-tail-call', '-', '-o', output], input=wat, text=True, check=True)
    return True


def compare(build, source, game, misses):
    scripts = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(scripts))
    if game in ('native', 'rocket'):
        sys.path.insert(0, str(scripts / 'unity'))
        from unity.native import desktop
        option = 'dont-fall' if game == 'native' else game
    else:
        from godot.record import desktop
        option = ()  # Only packs already recognized by the recorder.

    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        if not instrument(build / 'step.wasm', root / 'experiment.wasm'):
            raise ValueError('Unrecognized sparse guards or wasm2wat format')

        def replay(index):
            keys = misses[index][2]
            with ExitStack() as stack, (root / str(index)).open('wb') as out:
                data, advance = desktop(stack, source, [], option)
                if data['game'] != game:
                    raise ValueError('Desktop game does not match this cut')
                for tick, key in enumerate(keys):
                    frame, ended = advance(key, tick)
                    out.write(struct.pack('<I', len(frame)))
                    out.write(frame)
                    if ended:
                        break

        print(f'Replaying {len(misses)} misses on the desktop', flush=True)
        with ThreadPoolExecutor(3) as pool:
            list(pool.map(replay, range(len(misses))))
        subprocess.run(['node', Path(__file__).with_suffix('.mjs'), build, root],
                       input=json.dumps(misses), text=True, check=True)
