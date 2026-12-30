from importlib.util import find_spec
from io import BytesIO
import json
from pathlib import Path
import struct
import subprocess
from tempfile import TemporaryDirectory
import unittest

from build import slice_image
from lift import COVER, PAGE, Program
from record import read_image


class CodeSliceTest(unittest.TestCase):
    def test_offline_move_trains_only_its_marked_checkpoint(self):
        import window
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'recording.json'
            move = dict(game='racing', origin=2, recording='a'*64, keys=[6, 9, 17])
            take = {'game':'racing', 'from':2, 'to':6, 'keys':[1, 4, 5, 5, 4, 0],
                    'observations':move['recording'], 'moves':[move]}
            path.write_text(json.dumps(take))
            lead, demo, _, moves = window.select([str(path), 2, 6], 'racing', {})
            seeds, _ = window.branches('racing', demo, quick=True, moves=moves)
            self.assertEqual(lead + seeds['clip'], take['keys'])
            self.assertIn([6, 9, 17], seeds.values())
            for change in [dict(origin=1), dict(game='platformer'), dict(recording='b'*64),
                           dict(keys=[4]*5), dict(keys=[128])]:
                path.write_text(json.dumps(dict(take, moves=[move | change])))
                with self.subTest(change=change), self.assertRaises(ValueError):
                    window.select([str(path), 2, 6], 'racing', {})

    @unittest.skipUnless(find_spec('unicorn') and find_spec('iced_x86'), 'requires sparse x86-64 tools')
    def test_recorded_image_survives_recorder_and_forks_before_input(self):
        from contextlib import ExitStack
        import os
        import socket
        from recording import recorder
        # Keep only the compiler's two descriptors, as when a new recording
        # starts while a clip from the previous timeline is still building.
        with TemporaryDirectory() as tmp, ExitStack() as build:
            player = Path(tmp) / 'player'
            subprocess.run(['gcc', '-I', Path(__file__).parent, '-x', 'c', '-', '-o', player],
                           check=True, text=True, input='''
                #include "recording.h"
                static unsigned state[1024] = {73};
                int main(void) {
                    void *address = state;
                    write(0, &address, sizeof address);
                    raise(SIGSTOP);
                    unsigned delta;
                    while (recording_input(&delta, sizeof delta)) {
                        state[0] += delta;
                        write(0, state, sizeof state);
                    }
                }
            ''')
            with ExitStack() as session:
                channel, child = socket.socketpair(type=socket.SOCK_SEQPACKET)
                session.enter_context(channel)
                with child:
                    p = session.enter_context(subprocess.Popen([player], stdin=child))
                session.callback(p.kill)
                address, = struct.unpack('P', channel.recv(8))
                os.waitpid(p.pid, os.WUNTRACED)
                images = {}
                advance = recorder(session, channel, p, images, 37, None, None, None)
                for index, delta, expected in [(37, 8, 81), (38, 15, 96)]:
                    page = advance(index, struct.pack('<I', delta))
                    self.assertEqual(struct.unpack_from('<I', page)[0], expected)
                lease, fd, _ = images[37]
                build.callback(os.close, os.dup(lease))
                copy = os.dup(fd)
                build.callback(os.close, copy)
            self.assertEqual(images, {})
            self.assertEqual(os.pread(copy, 4, address), struct.pack('<I', 73))

    @unittest.skipUnless(find_spec('unicorn') and find_spec('iced_x86'), 'requires sparse x86-64 tools')
    def test_generated_code_distinguished_from_neighboring_data(self):
        from sparse import Trace
        entry, target = 0x40000000, 0x40002ffe
        # Write a constant into a mov spanning two pages, then execute it.
        # Moving the write past ret changes only adjacent data instead.
        for delta in (1, 6):
            code = b'\x48\xb8' + struct.pack('<Q', target) + b'\xc7\x40' + bytes([delta]) + b'\x34\x12\0\0\xff\xe0'
            pages = {entry: code, target-4094: bytes(4094) + b'\xb8\0', target+2: b'\0\0\0\xc3'}
            trace = Trace(entry, 0, 0x1f80, lambda page: pages[page].ljust(PAGE, b'\0'))
            list(trace.train([bytes(4)]))
            self.assertEqual(trace.changed_code, target if delta == 1 else None)

    @unittest.skipUnless(find_spec('unicorn') and find_spec('iced_x86'), 'requires sparse x86-64 tools')
    def test_lift_disjoint_code_and_data_with_matching_low_bits(self):
        from sparse import Trace
        entry, helper, counter = 0x40000000, 0x7f0040000000, 0x7f0140000000
        # Call a distant helper, add the live input to a persistent counter
        # spanning two pages, and return the previous value to the caller.
        pages = {
            entry: b'\x48\xb8' + struct.pack('<Q', helper) + b'\xff\xd0\xc3',
            helper: (b'\x48\xba' + struct.pack('<Q', counter + PAGE - 2) +
                     b'\x8b\x07\xf0\x0f\xc1\x02\x89\x07\xc3'),
            counter: b'private data'.ljust(PAGE-2, b'\0') + b'\x01\x00',
            counter + PAGE: b'\x02\x00',
        }
        trace = Trace(entry, 0, 0x1f80, lambda addr: pages[addr].ljust(PAGE, b'\0'))
        marks = {1: None}
        list(trace.train([struct.pack('<I', 5)], bookmarks=marks))
        # Resume twice from the same live counter. Neither fork's writes
        # may change the other fork or the initial bytes shipped in Wasm.
        for delta in (17, 65537):
            rows = trace.train([struct.pack('<I', delta), bytes(4)], resume=marks[1])
            self.assertEqual([int.from_bytes(row, 'little') for row in rows], [131078, 131078 + delta])
        with TemporaryDirectory() as folder:
            wasm = Path(folder) / 'step.wasm'
            trace.lift(wasm)
            self.assertNotIn(b'private data', wasm.read_bytes())
            result = subprocess.check_output(['node', '--input-type=module', '-', wasm], text=True, input='''
                import {readFileSync} from 'node:fs';
                const mod = new WebAssembly.Module(readFileSync(process.argv[2]));
                const g = new WebAssembly.Instance(mod, {host: {miss() { throw Error('miss'); }}}).exports;
                const io = new Uint32Array(g.memory.buffer, g.io.value, 1);
                for (const n of [17, 4, 0]) { io[0] = n; g.step(); console.log(io[0]); }
            ''', timeout=10)
            self.assertEqual(result.split(), ['131073', '131090', '131094'])

    def test_steering_practice_keeps_the_recorded_run_up_to_a_turn(self):
        from window import branches
        demo = [1]*17 + [20] + [0]*150
        for quick in (True, False):
            _, probes = branches('unity-test', demo, quick)
            self.assertIn([2]*len(demo), probes)
            self.assertIn(demo[:17] + [2]*151, probes)
            self.assertIn(demo[:18] + [8]*150, probes)
            if not quick:
                self.assertIn(demo[:17] + [0] + [2]*150, probes)

    def test_branch_practice_explores_other_histories_within_budget(self):
        from survey import branch_routes
        # Every comparison favors the first route. The last route is too
        # short to supply the prefix of any full-length alternative.
        samples = [[key]*240 for key in (1, 2, 4, 8, 16, 32)] + [[64]*80]
        approaches = {i: ((i, 0, 144+i), 128, 6) for i in range(96)}
        directed, exploration = branch_routes(samples, approaches)
        prefix = 240 - 132
        histories = [keys[:prefix] for keys in samples]
        self.assertEqual(len(directed), 96)
        self.assertTrue(all(keys[:prefix] == histories[0] for keys in directed))
        self.assertEqual(len(exploration), 48)
        self.assertTrue(any(keys[:prefix] != histories[0] for keys in exploration))
        self.assertTrue(all(keys[:prefix] in histories for keys in exploration))
        variants = directed + exploration
        self.assertEqual(len(set(map(tuple, variants))), len(variants))
        self.assertTrue(all(len(keys) == 240 and keys not in samples for keys in variants))

    @unittest.skipUnless(find_spec('unicorn') and find_spec('iced_x86'), 'requires sparse x86-64 tools')
    def test_wasm_survey_finds_untrained_reads_without_shipping_whole_pages(self):
        from concurrent.futures import ThreadPoolExecutor
        from hashlib import sha256
        from sparse import SAVED, Trace
        from survey import expand, probe
        # Accumulate inputs into a byte offset in EBX. The first new
        # four-byte value spans two previously visited pages.
        entry, table = 0x400000, 0x500000
        pages = {
            entry: b'\x48\xb8' + struct.pack('<Q', table) + bytes.fromhex('031f 8b0418 8907 c3'),
            table: b'left private data'.ljust(PAGE-1, b'\0') + b'W',
            table + PAGE: b'XYZ!more private data'.ljust(6000-PAGE, b'\0') + b'held',
            table + 2*PAGE: bytes(9000-2*PAGE) + b'goal private data',
        }
        worker = dict.fromkeys(SAVED, 0)  # parked throughout the test
        trace = Trace(entry, 0, 0x1f80, lambda a: pages[a].ljust(PAGE, b'\0'), worker)
        list(trace.train([struct.pack('<I', n) for n in (0, PAGE+9)]))
        with TemporaryDirectory() as tmp:
            wasm = Path(tmp) / 'step.wasm'
            check = Path(tmp) / 'check.mjs'
            check.write_text(f'''
                import {{probe}} from '{Path(__file__).with_name('survey.mjs').resolve().as_uri()}';
                import {{readFileSync}} from 'node:fs';
                const module = new WebAssembly.Module(readFileSync(process.argv[2]));
                probe(module, (mod, prepare) => {{
                  const g = new WebAssembly.Instance(mod, {{host:{{miss(p) {{throw RangeError(String(p));}}}}}}).exports;
                  prepare?.(g);
                  const io = new Uint32Array(g.memory.buffer, g.io.value, 1);
                  return Object.assign(n => {{ io[0] = n; g.step(); return io; }}, {{guest:g}});
                }}, () => false, ...process.argv.slice(4));
            ''')
            routes = [[PAGE-1], [PAGE+12, 0]]
            trace.lift(wasm)
            before = probe(check, routes, wasm=wasm)
            self.assertEqual([int(addr) for addr, _, _ in before[2]], [table+PAGE-1, table+PAGE+12])
            full = probe(check, routes, trace=trace)
            self.assertEqual(full[2], [])
            trace.lift(wasm)
            self.assertEqual(probe(check, routes, wasm=wasm), full)
            self.assertIn(b'XYZ\0', wasm.read_bytes())
            self.assertNotIn(b'private data', wasm.read_bytes())

            # Holding 3000 reaches 6000, then traps on an unmapped page.
            # Even an unsupported target must preserve the second read.
            held = [[3000, 3000]]
            self.assertTrue(probe(check, held, wasm=wasm)[2])
            required = [[3000], [17]]

            def resume(keys, tick, mark):
                if mode == 'cold':
                    raise ValueError('Cold code')
                branch = Trace(entry, 0, 0x1f80, trace.read_page, worker)
                frames = list(branch.train((struct.pack('<I', k) for k in keys[tick:]), resume=mark))
                if mode == 'incomplete':
                    branch.reads.clear()  # The candidate still traps after stripping.
                return branch.pages, branch.reads, branch.sizes, frames, {}

            with ThreadPoolExecutor(1) as pool:
                def submit(*args):
                    return pool.submit(resume, *args)

                for mode in ('cold', 'incomplete', 'valid'):
                    expanded, report = expand(check, trace, required, [17]*3, submit, lambda k, f: f, wasm=wasm)
                    self.assertEqual(probe(check, required, wasm=wasm), report)
                    self.assertEqual(probe(check, held, wasm=wasm), probe(check, held, trace=trace))
                    bounds = [[5999], [6001], [9001]]
                    self.assertEqual([keys for _, _, keys in probe(check, bounds, wasm=wasm)[2]], bounds)
                    self.assertEqual(bool(probe(check, [[9000]], wasm=wasm)[2]), mode != 'valid')
                    self.assertEqual(table + 2*PAGE in expanded.pages, mode == 'valid')
                    self.assertNotIn(b'private data', wasm.read_bytes())
                self.assertNotIn(table + 2*PAGE, trace.pages)

                # Shift each button into EBX. The four-frame samples can
                # approach 0b110 by holding to 0b111, but never release
                # early enough to reach the reward. No table reads to guide us.
                pages[entry] = bytes.fromhex('01db 031f 83fb06 7506 c7072a000000 c3')
                buttons = Trace(entry, 0, 0x1f80, trace.read_page, worker)
                list(buttons.train([bytes(4)]))
                release = [[1, 1, 0]]
                buttons.lift(wasm)
                self.assertEqual(probe(check, release, wasm=wasm)[2], [[str(entry+9), 2, release[0]]])
                expand(check, buttons, [[0], [1]], [0]*4, submit, lambda k, f: f, wasm=wasm)
                reward = sha256(struct.pack('<3I', 1, 1, 42)).hexdigest()
                self.assertEqual(probe(check, release, wasm=wasm), (3, [reward], []))
                self.assertNotIn(b'branches', wasm.read_bytes())

            # This table is indexed by the history of the last eight
            # buttons. Varying a hold should find a short tap followed by
            # release, without making the unused half of each row valid.
            pages[entry] = b'\x48\xb8' + struct.pack('<Q', table) + bytes.fromhex('01db 031f 8b04d8 8907 c3')
            pages[table] = b''.join(struct.pack('<I', i+256) + b'hide' for i in range(256))
            lookup = Trace(entry, 0, 0x1f80, trace.read_page)
            list(lookup.train([bytes(4)]))
            probe(check, [[0], [1]], trace=lookup, workers=1, demo=[0]*8, harvest=True)
            lookup.lift(wasm)
            self.assertNotIn(b'hide', wasm.read_bytes())
            self.assertNotIn(b'stamp', wasm.read_bytes())
            tap = [[1, 0]]
            self.assertEqual(probe(check, tap, wasm=wasm), probe(check, tap, trace=lookup))

            # Only slots 0, 1 and 6 are selected. Index 2 is provably
            # empty, 3 holds private data and 7 lies outside the samples.
            # MUL writes the high half into EDX, DIV the remainder.
            pages[table] = bytes(12) + b'seal' + bytes(16) + struct.pack('<I', 8)
            for code, shift, bounded in [
                    ('8b0f 83e107 8b048e', 0, True),
                    ('8b07 b908000000 f7e1 488d1496 8b02', 29, True),
                    ('8b07 31d2 f77620 89d1 eb00 8b048e', 0, True),
                    # The masked index crosses a jump. Only RBX survives
                    # the helper by contract, even when it just returns.
                    ('8b0f 83e107 eb00 488d1c8e e802000000 eb01 c3 4889da 8b02', 0, True),
                    ('8b0f 83e107 eb00 488d148e e802000000 eb01 c3 8b02', 0, False),
                    ('8b0f 83e107 7402 8a0f 8b048e', 0, False),  # one incoming edge clobbers CL
                    ('8b0f 83e107 83f906 7403 8b048e', 0, False),  # slot 6 never loaded
                    ('8b0f 83e107 8a0f 8b048e', 0, False)]:  # CL clobbers the masked index
                pages[entry] = b'\x48\xbe' + struct.pack('<Q', table) + bytes.fromhex(code + ' 8907 c3')
                lookup = Trace(entry, 0, 0x1f80, trace.read_page)
                list(lookup.train([struct.pack('<I', n << shift) for n in (0, 1, 6)]))
                report = probe(check, [[1 << shift], [6 << shift]], trace=lookup, workers=1, demo=[0]*4, harvest=True)
                self.assertFalse(report[2], code)
                lookup.lift(wasm)
                self.assertNotIn(b'seal', wasm.read_bytes())
                cases = [[n << shift] for n in (2, 3, 7)]
                misses = probe(check, cases, wasm=wasm)[2]
                self.assertEqual([keys for _, _, keys in misses], cases[1:] if bounded else cases, code)

            # The previous button selects a 36-byte record. A helper call
            # and a release check separate its LEA from the final field.
            # Only a press followed by release actually reads record 1.
            pages[table] = bytes(32) + b'zero' + b'hide'*8 + b'goal' + bytes(32) + b'seal'
            pages[entry] = b'\x48\xbe' + struct.pack('<Q', table) + bytes.fromhex(
                '488d04db 488d2c86 8b1f e802000000 eb01 c3 31c0 85db 7503 8b4520 8907 c3')
            records = Trace(entry, 0, 0x1f80, trace.read_page)
            list(records.train([bytes(4), struct.pack('<I', 1)]))
            probe(check, [[0], [1]], trace=records, workers=1, demo=[0]*4, harvest=True)
            records.lift(wasm)
            self.assertNotIn(b'hide', wasm.read_bytes())
            self.assertNotIn(b'hints', wasm.read_bytes())
            self.assertEqual(probe(check, tap, wasm=wasm), probe(check, tap, trace=records))
            self.assertEqual(probe(check, [[2, 0]], wasm=wasm)[2], [[str(table+104), 1, [2, 0]]])

    @unittest.skipUnless(find_spec('unicorn') and find_spec('iced_x86'), 'requires sparse x86-64 tools')
    def test_pose_relocation_requires_observed_zeros(self):
        from sparse import Trace
        # Read a transposed basis and position, then update X from input.
        # Omitting the first float gives the same bytes but no evidence
        # that the leading zero actually belonged to the transform.
        entry, data = 0x400000, 0x500000
        matrix = [0, 1, 0, 0, -1, 0, 0, 0, 0, 0, 1, 0, 5, 6, 7, 1]
        columns = [0, 1, 2, 4, 5, 6, 8, 9, 10, 12, 13, 14]
        rows = [0, 4, 8, 1, 5, 9, 2, 6, 10, 12, 13, 14]
        inputs = [struct.pack('<f', x) for x in (8, 11)]
        poses = [[matrix[:12]+[x, 6, 7, 1]] for x in (5, 8, 11)]
        request = dict(keys=[int.from_bytes(x, 'little') for x in inputs], ticks=[0, 1, 2],
                       layouts=dict(columns3=columns, rows=rows), views=poses, fov=[60]*3, groups=[poses])
        with TemporaryDirectory() as tmp:
            wasm = Path(tmp) / 'step.wasm'
            for skip in (0, 4):
                code = b'\x48\xb8' + struct.pack('<Q', data) + bytes.fromhex(
                    f'0f1040{skip:02x} 0f104810 0f105020 8b0f 894824 c3')
                pages = {entry: code, data: struct.pack('<12f', *(matrix[i] for i in rows))}
                trace = Trace(entry, 0, 0x1f80, lambda a: pages[a].ljust(PAGE, b'\0'))
                list(trace.train(inputs))
                trace.lift(wasm)
                result = subprocess.run(['node', Path(__file__).with_name('poses.mjs'), wasm],
                                        input=json.dumps(request), text=True, capture_output=True, timeout=10)
                if skip:
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn('No matching camera', result.stderr)
                else:
                    self.assertEqual(result.returncode, 0, result.stderr)
                    binding = json.loads(result.stdout)
                    words = binding['models'][0]['words']
                    self.assertEqual(binding['words'], words)
                    self.assertEqual([w-min(words) for w in words], [rows.index(i) for i in columns])

    @unittest.skipUnless(find_spec('unicorn') and find_spec('iced_x86'), 'requires sparse x86-64 tools')
    def test_reordered_instances_and_hidden_intact_pose(self):
        from sparse import Trace
        entry, data = 0x400000, 0x500000
        columns = [0, 1, 2, 4, 5, 6, 8, 9, 10, 12, 13, 14]

        def pose(x):
            return [1,0,0,0, 0,1,0,0, 0,0,1,0, x,3,4,1]

        # Two transforms with a byte 64 bytes after each. The first moves
        # with the camera. Clear the second byte at X=12, leaving its pose.
        code = b'\x48\xb8' + struct.pack('<Q', data) + bytes.fromhex(
            '0f1000 0f104810 0f105020 8a5040 8b0f 894824 480580000000 '
            '0f1000 0f104810 0f105020 8a5040 81f900004041 7504 c6404000 c3')
        pages = {entry: code, data: b''.join(struct.pack('<12f16xB63x', *(pose(x)[i] for i in columns), 7)
                                            for x in (2, 20))}
        inputs = [struct.pack('<f', x) for x in (6, 9, 12)]
        trace = Trace(entry, 0, 0x1f80, lambda a: pages[a].ljust(PAGE, b'\0'))
        list(trace.train(inputs))
        samples = [[pose(2), pose(20)], [pose(20), pose(6)], [pose(9), pose(20)], [pose(12)]]
        request = dict(keys=[int.from_bytes(x, 'little') for x in inputs], ticks=list(range(4)),
                       layouts=dict(columns3=columns), views=[[pose(x)] for x in (2, 6, 9, 12)],
                       fov=[60]*4, groups=[samples])
        with TemporaryDirectory() as tmp:
            wasm = Path(tmp) / 'step.wasm'
            trace.lift(wasm)
            command = ['node', Path(__file__).with_name('poses.mjs'), wasm]
            result = json.loads(subprocess.check_output(command, input=json.dumps(request).encode()))
            for model in result['models']:
                self.assertEqual(model['flag'], [model['words'][0]*4 + 64, 7])
            # An unexplained move must not be interpreted as a despawn.
            samples[-1].append(pose(18))
            failed = subprocess.run(command, input=json.dumps(request), capture_output=True, text=True)
            self.assertNotEqual(failed.returncode, 0)
            self.assertIn('Unbound draw', failed.stderr)

            # A repair adds pages below the transforms. Both the reused
            # camera matrix and the visibility byte must move with them.
            stage = dict(poseWords=result['words'], poseFlags=[[0, *result['models'][1]['flag']]])
            trace.bind(stage)
            trace.pages[data-PAGE] = bytes(PAGE)
            trace.lift(wasm)
            after = subprocess.check_output(['node', '--input-type=module', '-', wasm], text=True, input=f'''
                import {{readFileSync}} from 'node:fs';
                import {{machine, relocate}} from '{Path(__file__).with_name('sparse.mjs').resolve().as_uri()}';
                const g = machine(new WebAssembly.Module(readFileSync(process.argv[2])));
                const {{poseWords, poseFlags, posePages}} = {json.dumps(stage)};
                const view = new DataView(g.memory.buffer);
                const x = relocate(g, posePages, poseWords[9]*4);
                const flag = relocate(g, posePages, poseFlags[0][1]);
                console.log(view.getFloat32(x, true), view.getUint8(flag));
                view.setFloat32(g.io.value, 12, true);
                g.step();
                console.log(view.getFloat32(x, true), view.getUint8(flag));
            ''', timeout=10)
            self.assertEqual(after.split(), ['2', '7', '12', '0'])

    def test_rigid_motion_on_an_unfilmed_branch(self):
        # The first draw moves only after steering. The second moves
        # left for positive input; a stale copy follows it for one tick.
        def pose(x, camera=False):
            return [1,0,0,0, 0,1,0,0, 0,0,-1 if camera else 1,0, x,3,4,1]

        body = lambda x: struct.pack('<8f', 0,0,0,1, x,3,4,0)
        image = body(2) + body(2) + body(20) + struct.pack('<8f', 7,3,4,0, 0,0,0,1)
        request = dict(routes=['0000', '1111', '2222'], length=6, ticks=list(range(5)),
                       views=[pose(7+i, True) for i in range(5)], opening=[pose(20), pose(2)],
                       moving=[False, True], models=[[pose(2+i)] for i in range(5)])
        with TemporaryDirectory() as tmp:
            wasm = Path(tmp) / 'step.wasm'
            data = ''.join(f'\\{b:02x}' for b in image + b'\xff'*16)
            wat = f'''(module (memory (export "memory") 1)
                (global (export "io") i32 (i32.const 0))
                (global (export "image") i32 (i32.const 256))
                (global (export "valid") i32 (i32.const 384))
                (data (i32.const 256) "{data}")
                (func $add (param $p i32) (param $v f32)
                    (f32.store (local.get $p) (f32.add (f32.load (local.get $p)) (local.get $v))))
                (func (export "step")
                    (f32.store (i32.const 272) (f32.const 3))
                    (call $add (i32.const 304) (f32.sub (f32.const 1) (f32.load (i32.const 0))))
                    (if (f32.gt (f32.load (i32.const 8)) (f32.const 0))
                        (then (call $add (i32.const 336) (f32.load (i32.const 0)))))
                    (if (f32.eq (f32.load (i32.const 8)) (f32.const 3))
                        (then (f32.store (i32.const 320) (f32.const 1))
                              (f32.store (i32.const 332) (f32.const 0))))
                    (call $add (i32.const 352) (f32.const 1))
                    {''.join(f'(call $add (i32.const {i}) (f32.const 1))' for i in range(8,24,4))}))'''
            subprocess.run(['wat2wasm', '-', '-o', wasm], input=wat, text=True, check=True)
            command = ['node', Path(__file__).parents[1] / 'unity/rigid.mjs', wasm]
            binding = json.loads(subprocess.check_output(command, input=json.dumps(request).encode()))
            self.assertTrue(binding['reversed'])
            self.assertEqual(binding['slots'], [1, 0])
            self.assertEqual(binding['words'][::7], [76, 84, 88])
            self.assertEqual(binding['words'][3::7], [72, 80, 92])
            # Without the other mesh, both adjacent quaternions look valid.
            # Only the last GPU sample rules out the neighbor's rotation.
            solo = dict(request, opening=[pose(2)], moving=[True])
            binding = json.loads(subprocess.check_output(command, input=json.dumps(solo).encode()))
            self.assertEqual(binding['words'][3], 72)
            solo['ticks'] = list(range(4))
            failed = subprocess.run(command, input=json.dumps(solo), capture_output=True, text=True)
            self.assertIn('No unique shared rigid-body layout', failed.stderr)
            static = dict(request, views=[pose(7, True)] * 5)
            failed = subprocess.run(command, input=json.dumps(static), capture_output=True, text=True)
            self.assertNotEqual(failed.returncode, 0)
            self.assertIn('camera', failed.stderr)
            # Two controls moving the same way are not steering.
            same = wat.replace('(f32.load (i32.const 0))', '(f32.abs (f32.load (i32.const 0)))')
            subprocess.run(['wat2wasm', '-', '-o', wasm], input=same, text=True, check=True)
            failed = subprocess.run(command, input=json.dumps(request), capture_output=True, text=True)
            self.assertNotEqual(failed.returncode, 0)
            self.assertIn('No unique steering response', failed.stderr)

    @unittest.skipUnless(find_spec('unicorn') and find_spec('iced_x86'), 'requires sparse x86-64 tools')
    def test_optimistic_survey_separates_branch_directions_and_missing_data(self):
        from optimism import instrument
        from sparse import Trace
        # Both conditionals can reach the same unobserved RET. The second
        # input selects a table entry, independently of the branch outcome.
        entry, table = 0x400000, 0x500000
        code = (bytes.fromhex('833f01 7405 833f02 7501 c3 48b8') + struct.pack('<Q', table) +
                bytes.fromhex('8b4f04 8b0408 8907 c3'))
        pages = {entry: code, table: struct.pack('<II', 17, 42)}
        trace = Trace(entry, 0, 0x1f80, lambda a: pages[a].ljust(PAGE, b'\0'))
        list(trace.train([bytes(8)]))
        with TemporaryDirectory() as tmp:
            wasm, trial = Path(tmp) / 'step.wasm', Path(tmp) / 'trial.wasm'
            trace.lift(wasm)
            instrument(wasm, trial)
            subprocess.run(['node', '--input-type=module', '-', wasm, trial], check=True, timeout=10, text=True, input='''
                import assert from 'node:assert/strict';
                import {readFileSync} from 'node:fs';
                const [strict, trial] = process.argv.slice(2).map(p => new WebAssembly.Module(readFileSync(p)));
                function run(module, key, offset, allowance) {
                  const g = new WebAssembly.Instance(module, {host:{miss() {throw RangeError();}}}).exports;
                  if (allowance) g.allowance.value = allowance;
                  const io = new Uint32Array(g.memory.buffer, g.io.value, 2);
                  io.set([key, offset]); g.step();
                  return [io[0], g.used?.value];
                }
                for (const [key, offset, mask] of [[1,0,1], [2,0,2], [0,4,4], [1,4,5]]) {
                  assert.throws(() => run(strict, key, offset), RangeError);
                  assert.throws(() => run(trial, key, offset), RangeError);
                  assert.deepEqual(run(trial, key, offset, 2), [offset ? 0 : 17, mask]);
                }
                assert.throws(() => run(trial, 1, 4, 1), RangeError);
                assert.throws(() => run(trial, 0, 4096, 2), RangeError);
            ''')

    @unittest.skipUnless(find_spec('unicorn') and find_spec('iced_x86'), 'requires sparse x86-64 tools')
    def test_guest_writes_validate_only_the_bytes_written(self):
        from sparse import Trace
        # Store a dword at one offset and read back at another. Training
        # visits both pages, but never the bytes around their boundary.
        entry, table = 0x400000, 0x500000
        code = b'\x48\xb8' + struct.pack('<Q', table) + bytes.fromhex(
            '8b0f 8b5708 891408 8b4f04 8b0408 8907 c3')
        trace = Trace(entry, 0, 0x1f80, lambda a: (code if a == entry else b'').ljust(PAGE, b'\0'))
        list(trace.train([struct.pack('<III', n, n, 17) for n in (0, PAGE+8)]))
        with TemporaryDirectory() as tmp:
            wasm = Path(tmp) / 'step.wasm'
            trace.lift(wasm)
            subprocess.run(['node', '--input-type=module', '-', wasm], text=True, check=True, timeout=10, input='''
                import assert from 'node:assert/strict';
                import {readFileSync} from 'node:fs';
                const mod = new WebAssembly.Module(readFileSync(process.argv[2]));
                const g = new WebAssembly.Instance(mod, {host:{miss(p) { throw RangeError(String(p)); }}}).exports;
                const io = new Uint32Array(g.memory.buffer, g.io.value, 3);
                io.set([4095, 4095, 0x12345678]); g.step(); assert.equal(io[0], 0x12345678);
                io.set([32, 4095, 0]); g.step(); assert.equal(io[0], 0x12345678);
                io.set([4095, 4096, 0]); assert.throws(g.step, RangeError);
                io.set([4095, 4094, 0]); assert.throws(g.step, RangeError);
            ''')

    @unittest.skipUnless(find_spec('unicorn') and find_spec('iced_x86'), 'requires sparse x86-64 tools')
    def test_masked_update_preserves_but_does_not_reveal_missing_bits(self):
        from sparse import Trace
        # Load directly into DL, clear the low nibble, copy to EAX and clear
        # bit four before ORing in the input. Test bit four after MOVZX.
        # Modes 1 and 2 read the whole byte or test the preserved bit five.
        entry, table = 0x400000, 0x500000
        code = b'\x48\xbe' + struct.pack('<Q', table) + bytes.fromhex(
            '8b0f 4801ce 8a4f04 8a16 80e2f0 0fb6c2 24e0 08c8 8806 '
            '0fb606 a810 0f95c1 0fb6c9 890f 807f0500 740b 807f0501 7506 '
            '0fb606 8907 c3 a820 0f95c1 890f c3')
        pages = {entry: code, table: b'\xa9\xff\x65'}
        trace = Trace(entry, 0, 0x1f80, lambda addr: pages[addr].ljust(PAGE, b'\0'))
        list(trace.train([struct.pack('<IBB', 0, 7, mode) for mode in range(3)]))
        with TemporaryDirectory() as tmp:
            wasm = Path(tmp) / 'step.wasm'
            trace.lift(wasm)
            subprocess.run(['node', '--input-type=module', '-', wasm], text=True, check=True, timeout=10, input='''
                import assert from 'node:assert/strict';
                import {readFileSync} from 'node:fs';
                const mod = new WebAssembly.Module(readFileSync(process.argv[2]));
                const g = new WebAssembly.Instance(mod, {host:{miss() {throw RangeError();}}}).exports;
                const io = new Uint32Array(g.memory.buffer, g.io.value, 2);
                io.set([0, 0x113]); g.step(); assert.equal(io[0], 0xb3);
                io.set([0, 0x203]); g.step(); assert.equal(io[0], 1);
                io.set([1, 0x03]); g.step(); assert.equal(io[0], 0);
                io.set([2, 0x13]); g.step(); assert.equal(io[0], 1);
                io.set([2, 0x113]); assert.throws(g.step, RangeError);
                io.set([1, 0x203]); assert.throws(g.step, RangeError);
            ''')

    @unittest.skipUnless(find_spec('unicorn') and find_spec('iced_x86'), 'requires sparse x86-64 tools')
    def test_partial_push_can_be_discarded_but_not_read_before_overwrite(self):
        from sparse import Trace
        # Replace AL, mask it, then push RAX. Read byte 0 or 1 of the
        # alignment slot, optionally overwriting byte 0 first. Switch RSP
        # between the scratch stack and a mapped stack above 4 GiB.
        entry, table, stack = 0x400000, 0x500000, 0x100500000
        code = bytes.fromhex('4889e2 807f0900 740a 48bc') + struct.pack('<Q', stack+512)
        code += b'\x48\xbe' + struct.pack('<Q', table) + bytes.fromhex(
            '8b0f b800560000 8a040e 24e0 50 807f0800 7404 c6042479 '
            '8b4f04 0fb6040c 8907 4889d4 c3')
        pages = {entry: code, table: b'\xb9\x6d', stack: b''}
        trace = Trace(entry, 0, 0x1f80, lambda a: pages[a].ljust(PAGE, b'\0'))
        list(trace.train([struct.pack('<III', 0, 0, n) for n in (0, 257)]))
        with TemporaryDirectory() as tmp:
            wasm = Path(tmp) / 'step.wasm'
            trace.lift(wasm)
            subprocess.run(['node', '--input-type=module', '-', wasm], text=True, check=True, timeout=10, input='''
                import assert from 'node:assert/strict';
                import {readFileSync} from 'node:fs';
                const mod = new WebAssembly.Module(readFileSync(process.argv[2]));
                for (const stack of [0, 256]) {
                  const g = new WebAssembly.Instance(mod, {host:{miss() {throw RangeError();}}}).exports;
                  const io = new Uint32Array(g.memory.buffer, g.io.value, 3);
                  io.set([1, 1, stack]); g.step(); assert.equal(io[0], 0x56);
                  io.set([0, 0, stack]); g.step(); assert.equal(io[0], 0xa0);
                  io.set([1, 0, stack+1]); g.step(); assert.equal(io[0], 0x79);
                  io.set([1, 0, stack]); assert.throws(g.step, RangeError);
                }
            ''')

    @unittest.skipUnless(find_spec('unicorn') and find_spec('iced_x86'), 'requires sparse x86-64 tools')
    def test_sparse_step_bounds_a_spin_on_covered_code(self):
        from sparse import Trace
        # while (*io != 0) {}. The back edge is a known address even
        # though the training run never waits for the value to change.
        code = bytes.fromhex('833f00 75fb c3').ljust(PAGE, b'\0')
        trace = Trace(0x40000000, 0, 0x1f80, lambda addr: code)
        list(trace.train([bytes(4)]))
        with TemporaryDirectory() as folder:
            wasm = Path(folder) / 'spin.wasm'
            trace.lift(wasm)
            subprocess.run(['node', '--input-type=module', '-', wasm], text=True, check=True, timeout=10, input='''
                import assert from 'node:assert/strict';
                import {readFileSync} from 'node:fs';
                const mod = new WebAssembly.Module(readFileSync(process.argv[2]));
                const g = new WebAssembly.Instance(mod, {host: {miss() { throw Error('miss'); }}}).exports;
                const io = new Uint32Array(g.memory.buffer, g.io.value, 1);
                g.step();
                io[0] = 1; assert.throws(g.step, /miss/);
                io[0] = 0; g.step();
            ''')

    @unittest.skipUnless(find_spec('unicorn') and find_spec('iced_x86'), 'requires sparse x86-64 tools')
    def test_sparse_wake_does_not_authorize_other_syscalls(self):
        from sparse import Trace
        # Load the syscall and operation from live input. Only a private
        # wake can return zero without another guest thread running.
        code = bytes.fromhex('8b07 8b7704 0f05 8907 c3').ljust(PAGE, b'\0')
        trace = Trace(0x40000000, 0, 0x1f80, lambda addr: code)
        self.assertEqual(list(trace.train([struct.pack('<II', 202, 129)])), [struct.pack('<II', 0, 129)])
        with self.assertRaises(ValueError):
            list(trace.train([struct.pack('<II', 202, 128)]))
        with TemporaryDirectory() as folder:
            wasm = Path(folder) / 'wake.wasm'
            trace.lift(wasm)
            subprocess.run(['node', '--input-type=module', '-', wasm], text=True, check=True, timeout=10, input='''
                import assert from 'node:assert/strict';
                import {readFileSync} from 'node:fs';
                const mod = new WebAssembly.Module(readFileSync(process.argv[2]));
                const g = new WebAssembly.Instance(mod, {host: {miss() { throw Error('miss'); }}}).exports;
                const io = new Uint32Array(g.memory.buffer, g.io.value, 2);
                io.set([202, 129]); g.step(); assert.equal(io[0], 0);
                io.set([202, 128]); assert.throws(g.step, WebAssembly.RuntimeError);
                io.set([39, 129]); assert.throws(g.step, WebAssembly.RuntimeError);
            ''')

    @unittest.skipUnless(find_spec('unicorn') and find_spec('iced_x86'), 'requires sparse x86-64 tools')
    def test_sparse_sse_matches_unicorn(self):
        from sparse import Trace
        # Save each result independently, including untouched lanes.
        data = (struct.pack('<8f', 1.25, -2.75, 3.5, -5.75, 6.5, 3.75, -7.25, 8.5)
                + bytes.fromhex('0f 80 21 7e 43 02 00 81 04 ff 17 90 77 08 0c 0d')
                + struct.pack('<4f', float('nan'), 2**31, -2**32, float('inf'))
                + struct.pack('<dI4x', -2.75, 0x5f80)
                + struct.pack('<4f', 2**26, 1, -2**26, 1)
                + struct.pack('<4I', 0x3f800000, 0xbffc0000, 0x80000001, 0x7e800000))
        cases = [
            'pinsrq $1, %rax, %xmm1', 'pinsrd $2, 20(%rdi), %xmm1',
            'pextrq $1, %xmm2, %rax; movq %rax, %xmm1', 'pextrd $2, %xmm2, %eax; movq %rax, %xmm1',
            'movups %xmm1, -24(%rsp); extractps $3, %xmm2, -20(%rsp); movups -24(%rsp), %xmm1',
            'insertps $0x98, %xmm2, %xmm1', 'insertps $0xe1, 20(%rdi), %xmm1',
            'movddup 24(%rdi), %xmm1', 'movddup %xmm2, %xmm1', 'pblendvb %xmm0, %xmm2, %xmm1',
            'movsldup %xmm2, %xmm1', 'movshdup %xmm1, %xmm1', 'pblendw $0x96, %xmm2, %xmm1',
            'blendps $9, %xmm2, %xmm1', 'blendvps %xmm0, %xmm2, %xmm1', 'pshufb 32(%rdi), %xmm1',
            'blendvpd %xmm0, %xmm2, %xmm1',
            'palignr $5, %xmm2, %xmm1', 'palignr $21, %xmm2, %xmm1', 'palignr $32, %xmm2, %xmm1',
            'pmovsxwq %xmm0, %xmm1', 'pmovsxwq 32(%rdi), %xmm1', 'pmovzxdq %xmm1, %xmm1',
            'pmovzxwd %xmm0, %xmm1', 'pmovzxwd 36(%rdi), %xmm1', 'pminsd %xmm2, %xmm1',
            'pminud %xmm2, %xmm1', 'pmaxsd %xmm2, %xmm1', 'pmaxud %xmm2, %xmm1',
            'pcmpgtq %xmm0, %xmm1', 'pcmpeqw 16(%rdi), %xmm1',
            'sqrtpd %xmm2, %xmm1', 'psrld $21, %xmm1', 'psrld $32, %xmm1', 'psrad $33, %xmm1',
            'psraw $8, %xmm1', 'psraw $16, %xmm1',
            'movaps %xmm0, %xmm1; psllw $8, %xmm1', 'psllw $16, %xmm1',
            'packssdw %xmm0, %xmm1', 'packsswb 32(%rdi), %xmm1',
            'pcmpeqd %xmm1, %xmm1; ptest %xmm2, %xmm1; setz %al; setc %ah; movq %rax, %xmm1',
            'pxor %xmm1, %xmm1; ptest 16(%rdi), %xmm1; setz %al; setc %ah; movq %rax, %xmm1',
            'addsubps %xmm2, %xmm1', 'dpps $0x7f, %xmm2, %xmm1', 'dpps $0xa5, %xmm2, %xmm1',
            'cvttps2dq %xmm1, %xmm1', 'cvttps2dq 48(%rdi), %xmm1',
            'cvtps2pd %xmm1, %xmm1; cvttpd2dq %xmm1, %xmm1',
            'cvtps2pd 48(%rdi), %xmm3; cvttpd2dq %xmm3, %xmm1',
            'cvtdq2pd %xmm1, %xmm1', 'cvtdq2pd 36(%rdi), %xmm1',
            'cvttss2si 4(%rdi), %eax; movq %rax, %xmm1', 'cvttss2si 48(%rdi), %rax; movq %rax, %xmm1',
            'cvttss2si 52(%rdi), %eax; movq %rax, %xmm1', 'cvttsd2si 64(%rdi), %rax; movq %rax, %xmm1',
            'roundss $10, %xmm1, %xmm1', 'roundss $9, 4(%rdi), %xmm1',
            'movsd 64(%rdi), %xmm3; roundsd $9, %xmm3, %xmm1',
            'cvtps2pd %xmm1, %xmm1; roundpd $0, %xmm1, %xmm1',
            'cvtps2pd %xmm2, %xmm3; roundpd $1, %xmm3, %xmm1',
            'ldmxcsr 72(%rdi); cvtps2pd %xmm1, %xmm1; roundpd $4, %xmm1, %xmm1',
            'ldmxcsr 72(%rdi); roundsd $4, 64(%rdi), %xmm1',
            'mov (%rdi), %rdx; mov $64, %cl; shld %cl, %rdx, %rax; movq %rax, %xmm1',
            'mov (%rdi), %rdx; mov $75, %cl; shrd %cl, %rdx, %rax; movq %rax, %xmm1',
            'mov (%rdi), %edx; mov $17, %cl; shld %cl, %edx, %eax; movq %rax, %xmm1',
            'tzcnt %rax, %rax; movq %rax, %xmm1', 'xor %eax, %eax; tzcnt %rax, %rax; movq %rax, %xmm1',
            'btl $8, 36(%rdi); setc %al; btl $9, 36(%rdi); setc %ah; movq %rax, %xmm1',
            'movntps %xmm2, 48(%rdi); sfence; movaps 48(%rdi), %xmm1',
            'movntdq %xmm0, 48(%rdi); sfence; movaps 48(%rdi), %xmm1',
            # Forward overlapping string moves repeat the first three bytes.
            'movups %xmm0, -24(%rsp); mov %rdi, %rdx; lea -24(%rsp), %rsi; lea 3(%rsi), %rdi; '
            'mov $13, %ecx; rep movsb; movups -16(%rdi), %xmm1; mov %rdx, %rdi',
        ]
        asm = 'movaps 16(%rdi), %xmm2; movaps 32(%rdi), %xmm0\n'
        # Real x86 sums (2**26 + 1) and (-2**26 + 1) separately, then
        # cancels to +0. Unicorn 2.1.4 instead reduces left-to-right to 1.
        asm += ('movaps 80(%rdi), %xmm9; movaps %xmm9, %xmm1; shufps $0x55, %xmm1, %xmm1; '
                'dpps $0xff, %xmm9, %xmm1; movaps %xmm1, 80(%rdi)\n')
        asm += 'movaps 96(%rdi), %xmm6; rcpps %xmm6, %xmm10; movaps %xmm10, 96(%rdi)\n'
        for n, case in enumerate(cases):
            asm += f'movaps (%rdi), %xmm1; mov 16(%rdi), %rax; {case}; movaps %xmm1, {len(data)+16*n}(%rdi)\n'
        with TemporaryDirectory() as folder:
            obj, raw, wasm = (Path(folder) / f'sse.{ext}' for ext in ('o', 'bin', 'wasm'))
            subprocess.run(['x86_64-linux-gnu-as', '-o', obj], input=asm + 'ret\n', text=True, check=True)
            subprocess.run(['x86_64-linux-gnu-objcopy', '-O', 'binary', '-j', '.text', obj, raw], check=True)
            trace = Trace(0x40000000, 0, 0x1f80, lambda addr: raw.read_bytes().ljust(PAGE, b'\0'))
            expected, = trace.train([data + bytes(16*len(cases))])
            trace.lift(wasm)
            actual = subprocess.check_output(['node', '--input-type=module', '-', wasm, data.hex(), str(len(expected))],
                                             timeout=10, input=b'''
                import {readFileSync} from 'node:fs';
                const mod = new WebAssembly.Module(readFileSync(process.argv[2]));
                const g = new WebAssembly.Instance(mod, {host: {miss() { throw Error('miss'); }}}).exports;
                const io = Buffer.from(g.memory.buffer, g.io.value, +process.argv[4]);
                io.set(Buffer.from(process.argv[3], 'hex')); g.step(); process.stdout.write(io);
            ''')
        self.assertEqual(expected[80:96], bytes(16))
        self.assertEqual(actual[80:96], bytes(16))
        # Intel hardware: approximate 1, midpoint rounding, signed
        # subnormal input and a reciprocal flushed to zero.
        for output in (expected, actual):
            self.assertEqual(struct.unpack_from('<4I', output, 96), (0x3f7ff000, 0xbf020000, 0xff800000, 0))
        for n, case in enumerate(cases):
            with self.subTest(case=case):
                at = len(data) + 16*n
                self.assertEqual(actual[at:at+16], expected[at:at+16])

    @unittest.skipUnless(find_spec('unicorn') and find_spec('iced_x86'), 'requires sparse x86-64 tools')
    def test_sparse_product_and_overflow(self):
        from sparse import Trace
        # Store both unsigned and signed RDX:RAX, carry and overflow.
        code = bytes.fromhex('488b07 48f76708 48894718 48895720 0f924728 0f904729 '
                             '488b07 48f76f08 488907 48895708 0f924710 0f904711 c3').ljust(PAGE, b'\0')
        trace = Trace(0x40000000, 0, 0x1f80, lambda addr: code)
        list(trace.train([bytes(48)]))
        with TemporaryDirectory() as folder:
            wasm = Path(folder) / 'multiply.wasm'
            trace.lift(wasm)
            subprocess.run(['node', '--input-type=module', '-', wasm], text=True, check=True, timeout=10, input='''
                import assert from 'node:assert/strict';
                import {readFileSync} from 'node:fs';
                const mod = new WebAssembly.Module(readFileSync(process.argv[2]));
                const g = new WebAssembly.Instance(mod, {host: {miss() { throw Error('miss'); }}}).exports;
                const io = new BigUint64Array(g.memory.buffer, g.io.value, 6);
                for (const [a,b] of [[1n<<63n,2n], [0xffffffffffffffffn,0xfffffffdffffffffn],
                                    [0xffffffffn,0x100000001n], [5n,0n], [1n<<63n,1n]]) {
                    io.set([a,b]); g.step();
                    assert.equal(io[3] + (io[4]<<64n), a*b);
                    assert.equal(io[5], a*b >> 64n ? 257n : 0n);
                    const signed = BigInt.asIntN(64,a)*BigInt.asIntN(64,b);
                    assert.equal(io[0] + (io[1]<<64n), BigInt.asUintN(128,signed));
                    assert.equal(io[2], BigInt.asIntN(64,signed) === signed ? 0n : 257n);
                }
            ''')

    @unittest.skipUnless(find_spec('unicorn') and find_spec('iced_x86'), 'requires sparse x86-64 tools')
    def test_wide_unsigned_division(self):
        from sparse import Trace
        # Load RDX:RAX and divide by the third input word, storing both results.
        code = bytes.fromhex('488b07 488b5708 48f77710 488907 48895708 c3').ljust(PAGE, b'\0')
        trace = Trace(0x40000000, 0, 0x1f80, lambda addr: code)
        list(trace.train([struct.pack('<QQQ', 0, 1, 3)]))
        with TemporaryDirectory() as folder:
            wasm = Path(folder) / 'division.wasm'
            trace.lift(wasm)
            subprocess.run(['node', '--input-type=module', '-', wasm], text=True, check=True, timeout=10, input='''
                import assert from 'node:assert/strict';
                import {readFileSync} from 'node:fs';
                const mod = new WebAssembly.Module(readFileSync(process.argv[2]));
                const g = new WebAssembly.Instance(mod, {host: {miss() { throw Error('miss'); }}}).exports;
                const io = new BigUint64Array(g.memory.buffer, g.io.value, 3), max = (1n<<64n)-1n;
                for (const [low,high,d] of [[9n,0n,4n],[max,1n,3n],[max,max-1n,max],[17n,1n<<63n,max]]) {
                    io.set([low, high, d]); g.step();
                    const n = (high<<64n) + low;
                    assert.deepEqual([...io], [n/d, n%d, d]);
                }
                io.set([0n, 9n, 9n]); assert.throws(g.step, WebAssembly.RuntimeError);
                io.fill(0n); assert.throws(g.step, WebAssembly.RuntimeError);
            ''')

    @unittest.skipUnless(find_spec('unicorn') and find_spec('iced_x86'), 'requires sparse x86-64 tools')
    def test_sparse_animation_remainder(self):
        from sparse import Trace
        # Load period then time. Repeat fprem while C2 is set, pop both slots.
        code = bytes.fromhex('dd4708 dd07 d9f8 dfe0 f6c404 75f7 ddd9 dd1f c3').ljust(PAGE, b'\0')
        trace = Trace(0x40000000, 0, 0x1f80, lambda addr: code)
        list(trace.train([struct.pack('<dd', 3.5, 1.5)]))
        with TemporaryDirectory() as folder:
            wasm = Path(folder) / 'period.wasm'
            trace.lift(wasm)
            subprocess.run(['node', '--input-type=module', '-', wasm], text=True, check=True, timeout=10, input='''
                import assert from 'node:assert/strict';
                import {readFileSync} from 'node:fs';
                const mod = new WebAssembly.Module(readFileSync(process.argv[2]));
                const g = new WebAssembly.Instance(mod, {host: {miss() { throw Error('miss'); }}}).exports;
                const io = new Float64Array(g.memory.buffer, g.io.value, 2);
                for (const [x,y] of [[-.5,3], [-4,2], [3.5,-1.5], [2**100,.3], [2,0], [NaN,2], [1,Infinity]]) {
                    io.set([x,y]); g.step(); assert.equal(io[0], x % y);
                }
            ''')

    @unittest.skipUnless(find_spec('unicorn') and find_spec('iced_x86'), 'requires sparse x86-64 tools')
    def test_sparse_worker_resumes_with_its_own_stack_and_tls(self):
        from sparse import Trace
        from survey import probe
        # Both stacks return from the same syscall stub. Each wake adds
        # worker TLS (7, not main's 3) to a persistent register and publishes
        # the result to the shared futex word before waiting on that value.
        entry, stub, job, stack, data = (0x40000000 + PAGE*i for i in range(5))
        call = b'\x48\xb9' + struct.pack('<Q', stub) + b'\xff\xd1'
        pages = {
            entry: (b'\x48\x89\xfb\xbf' + struct.pack('<I', data) + bytes.fromhex('be81000000 ba01000000')
                    + call + bytes.fromhex('8b07 ff470c 833b2a 7403 8903 c3 03470c 8903 c3')),
            stub: bytes.fromhex('b8ca000000 0f05 c3'),
            job: (bytes.fromhex('64 031c2500000000 891f 89da be80000000') + call + bytes.fromhex('eb e1')),
            stack: bytes(512) + struct.pack('<Q', job),
            data: struct.pack('<III', 0, 3, 7),
        }
        worker = dict(r3=1, r4=stack+512, r5=0, r12=0, r13=0, r14=0, r15=0,
                      fs=data+8, mxcsr=0x1f80, futex=data, resume=stub+7)
        trace = Trace(entry, data+4, 0x1f80, lambda addr: pages[addr].ljust(PAGE, b'\0'), worker)
        self.assertEqual(list(trace.train([bytes(4)]*2)), [struct.pack('<I', n) for n in (8, 15)])
        with TemporaryDirectory() as folder:
            wasm = Path(folder) / 'worker.wasm'
            trace.lift(wasm)
            subprocess.run(['node', '--input-type=module', '-', wasm], text=True, check=True, timeout=10, input='''
                import assert from 'node:assert/strict';
                import {readFileSync} from 'node:fs';
                const mod = new WebAssembly.Module(readFileSync(process.argv[2]));
                const g = new WebAssembly.Instance(mod, {host: {miss() { throw Error('miss'); }}}).exports;
                for (const n of [8, 15, 22]) assert.equal(new Uint32Array(g.memory.buffer, g.step(), 1)[0], n);
                assert.equal(g.wakes.value, 3);
            ''')
            # Input 42 reaches an unseen block *after* waking the worker
            # and incrementing a heap counter. Restart before both writes.
            check = Path(folder) / 'probe.mjs'
            check.write_text(f'''
                import {{probe}} from '{Path(__file__).with_name('survey.mjs').resolve().as_uri()}';
                import {{machine}} from '{Path(__file__).with_name('sparse.mjs').resolve().as_uri()}';
                import {{readFileSync}} from 'node:fs';
                probe(new WebAssembly.Module(readFileSync(process.argv[2])), (mod, prepare) => {{
                  const guest = machine(mod, prepare);
                  const io = new Uint32Array(guest.memory.buffer, guest.io.value, 1);
                  return Object.assign(n => {{ io[0] = n; guest.step(); return io; }}, {{guest}});
                }}, () => false, ...process.argv.slice(4));
            ''')
            for release in (None, wasm):
                frontier = []
                probe(check, [[0, 0, 0, 42]], trace=trace, wasm=release, frontier=frontier)
                (at, keys, mark, prefix), = frontier
                self.assertEqual(at, 3)
                self.assertEqual(prefix, [[8], [15], [22]] if release else None)
                result = list(trace.train([struct.pack('<I', keys[at])], resume=mark))
                self.assertEqual(result, [struct.pack('<I', 29 + 4)])

    @unittest.skipUnless(find_spec('iced_x86'), 'requires the x86-64 build tools')
    def test_signal_then_broadcast_across_saves(self):
        import amd64
        # Two workers sleep on condition 1 under mutex 2. Each appends
        # its digit to the shared result and goes back to sleep. Main
        # immediately relocks after signaling, competing with the wakeup.
        with TemporaryDirectory() as folder:
            binary = Path(folder) / 'workers.so'
            subprocess.run(['x86_64-linux-gnu-gcc', '-shared', '-nostdlib', '-x', 'assembler', '-', '-o', binary],
                           check=True, text=True, input='''
                .cfi_startproc
                entry: mov $2, %edi
                       call pthread_mutex_lock@PLT
                       mov $1, %edi
                       call pthread_cond_signal@PLT
                       mov $2, %edi
                       call pthread_mutex_unlock@PLT
                       mov $2, %edi
                       call pthread_mutex_lock@PLT
                       mov $2, %edi
                       call pthread_mutex_unlock@PLT
                       call SDL_RenderPresent@PLT
                       mov $1, %edi
                       call pthread_cond_broadcast@PLT
                       call SDL_RenderPresent@PLT
                       jmp entry
                .cfi_endproc
                .cfi_startproc
                worker: imul $10, 0x100000, %eax
                        add %ebx, %eax
                        mov %eax, 0x100000
                        mov $1, %edi
                        mov $2, %esi
                        call pthread_cond_wait@PLT
                        jmp worker
                .cfi_endproc
            ''')
            symbols = subprocess.check_output(['nm', '--defined-only', binary], text=True)
            pc = {name: int(addr, 16) for addr, kind, name in map(str.split, symbols.splitlines()) if kind == 't'}
            regs = [0, pc['entry'], 0x101000] + [0] * 61
            program = Program(amd64, binary, 0, regs, [(0x100000, 0x101000, 0x100000)])
            wasm = binary.with_suffix('.wasm')
            program.lift(wasm)
            result = subprocess.check_output(['node', '--input-type=module', '-', wasm, str(pc['worker'])],
                                             cwd=Path(__file__).parent, text=True, timeout=10, input='''
                import { readFileSync } from 'node:fs';
                import { restore } from './runtime.mjs';
                const module = new WebAssembly.Module(readFileSync(process.argv[2]));
                const workers = [1, 2].map(i => ({ pc: +process.argv[3], registers: { r3: i, r4: 0x101000 - 256*i } }));
                const state = { arch: 'amd64', keys: {}, workers, conditions: [[1,2,1],[1,2,2]],
                  watch: { result: [0x100000,4,false,0] }, metric: ['result',0] };
                const image = Buffer.alloc(4104);
                image.writeUInt32LE(0x100000); image.writeUInt32LE(4096, 4);
                let game = restore(module, image, state, {});
                for (let i = 0; i < 3; i++) {
                  game.step(0);
                  console.log(game.metric);
                  const cut = game.snapshot();
                  game = restore(module, cut.image, JSON.parse(JSON.stringify(cut.state)), {});
                }
            ''')
            self.assertEqual(result.split(), ['1', '121', '1212'])

    @unittest.skipUnless(find_spec('iced_x86'), 'requires the x86-64 build tools')
    def test_remove_only_impossible_returns(self):
        import amd64
        # Only entry was observed. One branch in maybe can return, but
        # neither arm of never can if both external calls are unavailable.
        with TemporaryDirectory() as folder:
            binary = Path(folder) / 'calls.so'
            subprocess.run(['x86_64-linux-gnu-gcc', '-shared', '-nostdlib', '-x', 'assembler', '-', '-o', binary],
                           check=True, text=True, input='''
                .cfi_startproc
                entry: call maybe
                next:  lea callback(%rip), %rdi
                       call never
                after: ret
                .cfi_endproc
                .cfi_startproc
                maybe: test %edi, %edi
                       jz failed
                       ret
                .cfi_endproc
                .cfi_startproc
                never: test %esi, %esi
                       jz failed
                       call first@PLT
                       ret
                failed: call second@PLT
                        ret
                .cfi_endproc
                .cfi_startproc
                callback: ret
                .cfi_endproc
            ''')
            symbols = subprocess.check_output(['nm', '--defined-only', binary], text=True)
            pc = {name: int(addr, 16) for addr, kind, name in map(str.split, symbols.splitlines()) if kind == 't'}
            program = Program(amd64, binary, 0, [0, pc['entry']], [])
            # The sparse lift sees just one interior PC, plus an unrelated
            # library PC that overlaps the game's callback. Keep the two
            # direct callees, but don't mistake library hits for game code.
            trace = Path(folder) / 'calls-0'
            trace.write_text(f'ob={binary}\n{pc["next"]:#x} 0 1\nob=lib.so\n{pc["callback"]:#x} 0 1\n')
            sparse = Program(amd64, binary, 0, [0, pc['entry']], [], traces=[trace])
            self.assertIn(pc['maybe'], sparse.blocks)
            self.assertIn(pc['never'], sparse.blocks)
            self.assertNotIn(pc['callback'], sparse.blocks)
        tags = bytearray(COVER + len(program.blocks))
        tags[COVER + list(program.blocks).index(pc['entry'])] = 1
        _, kept = program.closure(tags, {'first', 'second'})
        self.assertNotIn(pc['after'], kept)
        for name in ['next', 'never', 'failed', 'callback']:
            self.assertIn(pc[name], kept)
        _, kept = program.closure(tags, {'second'})
        self.assertIn(pc['after'], kept)


class MemoryImageTest(unittest.TestCase):
    def test_skipped_text_mapping_does_not_erase_relocated_data(self):
        base, addr = 0x7f0000000000, 256 * PAGE
        regions = [(base, base + PAGE, addr), (base + 1024 * PAGE, base + 1025 * PAGE, addr + 2 * PAGE)]
        image = struct.pack('<II', addr + 2 * PAGE, PAGE) + b'x' * PAGE
        tags = bytes(258) + b'\2'
        packed, *_ = slice_image(image, tags, base + PAGE, base + 1024 * PAGE, regions)
        self.assertEqual(packed, image)

    def test_high_addresses_with_identical_low_bits_do_not_alias(self):
        first, second = 0x555500001000, 0x7fff00001000
        pointers = struct.pack('<QQ', first, second).ljust(PAGE, b'\0')
        raw = BytesIO(b''.join(struct.pack('<QQ', p, PAGE) + pointers
                               for p in [first, first + 2 * PAGE, second]))
        regions, image = read_image(raw, 'amd64')
        self.assertEqual(len(regions), 2)
        a, b = (region[2] for region in regions)
        self.assertGreater(b, a + 3 * PAGE)
        self.assertEqual(image, b''.join(struct.pack('<II', p, PAGE) + pointers
                                         for p in [a, a + 2 * PAGE, b]))

    def test_retain_neighbors_within_mapping_and_erase_only_code(self):
        base = 256 * PAGE
        image = (struct.pack('<II', base, 7 * PAGE) + b''.join(bytes([i]) * PAGE for i in range(1, 8))
                 + struct.pack('<II', base + 7 * PAGE, PAGE) + b'private'.ljust(PAGE, b'\0'))
        tags = bytes(256) + bytes([1, 2, 1, 1, 1, 1, 2, 1])
        packed, touched, kept, total = slice_image(image, tags, base + PAGE - 2, base + PAGE + 3, [])
        self.assertEqual((touched, kept, total), (2, 5, 8))
        self.assertEqual(packed, struct.pack('<II', base, 3 * PAGE) + b'\1' * (PAGE - 2)
                         + bytes(5) + b'\2' * (PAGE - 3) + b'\3' * PAGE
                         + struct.pack('<II', base + 5 * PAGE, 2 * PAGE) + b'\6' * PAGE + b'\7' * PAGE)

    def test_keep_counted_pointer_lists_between_observed_pages(self):
        base, raw = 256 * PAGE, 0x555512340000
        data = bytearray(15 * PAGE)
        # A spatial index on page 0 names an unvisited bucket that straddles
        # two pages. Both objects in it already belong to the cut.
        start = 5 * PAGE - 8
        struct.pack_into('<QQQI', data, 8, raw + start, raw + start + 16, raw + start + 32, 2)
        struct.pack_into('<QQ', data, start, raw + 72, raw + 14 * PAGE)
        # Don't follow a bad count, links to cold objects, or a nested list
        # reached only by retaining the bucket above.
        for at, page, count, target in [(40, 7, 2, 0), (72, 8, 1, 10), (5 * PAGE + 16, 9, 1, 0)]:
            p = raw + page * PAGE
            struct.pack_into('<QQQI', data, at, p, p + 8, p + 8, count)
            struct.pack_into('<Q', data, page * PAGE, raw + target * PAGE)
        tags = bytes(256) + b'\2' + b'\1' * 13 + b'\2'
        regions = [(raw - PAGE, raw + len(data), base - PAGE)]
        image = struct.pack('<II', base, len(data)) + data
        packed, touched, kept, total = slice_image(image, tags, 0, 0, regions)
        self.assertEqual((touched, kept, total), (2, 6, 15))
        self.assertEqual(packed, b''.join(struct.pack('<II', base + p, 2 * PAGE) + data[p:p + 2 * PAGE]
                                          for p in (0, 4 * PAGE, 13 * PAGE)))

    def test_reject_truncated_image_even_when_missing_page_is_cold(self):
        with self.assertRaises(ValueError):
            slice_image(struct.pack('<II', 256 * PAGE, PAGE) + bytes(PAGE - 1), bytes(257), 0, 0, [])
