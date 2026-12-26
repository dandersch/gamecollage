from importlib.util import find_spec
from io import BytesIO
from pathlib import Path
import struct
import subprocess
from tempfile import TemporaryDirectory
import unittest

from build import slice_image
from lift import COVER, PAGE, Program
from record import read_image


class CodeSliceTest(unittest.TestCase):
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
        list(trace.train([struct.pack('<I', 5)]))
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
    def test_sparse_unsigned_product_and_overflow(self):
        from sparse import Trace
        # mulq 8(%rdi); store RDX:RAX, carry and overflow in the exchange page.
        code = bytes.fromhex('488b07 48f76708 488907 48895708 0f924710 0f904711 c3').ljust(PAGE, b'\0')
        trace = Trace(0x40000000, 0, 0x1f80, lambda addr: code)
        list(trace.train([bytes(18)]))
        with TemporaryDirectory() as folder:
            wasm = Path(folder) / 'multiply.wasm'
            trace.lift(wasm)
            subprocess.run(['node', '--input-type=module', '-', wasm], text=True, check=True, timeout=10, input='''
                import assert from 'node:assert/strict';
                import {readFileSync} from 'node:fs';
                const mod = new WebAssembly.Module(readFileSync(process.argv[2]));
                const g = new WebAssembly.Instance(mod, {host: {miss() { throw Error('miss'); }}}).exports;
                const io = new BigUint64Array(g.memory.buffer, g.io.value, 3);
                for (const [a,b] of [[1n<<63n,2n], [0xffffffffffffffffn,0xfffffffdffffffffn],
                                    [0xffffffffn,0x100000001n], [5n,0n]]) {
                    io.set([a,b,0n]); g.step();
                    assert.equal(io[0] + (io[1]<<64n), a*b);
                    assert.equal(io[2], a*b >> 64n ? 257n : 0n);
                }
            ''')

    @unittest.skipUnless(find_spec('unicorn') and find_spec('iced_x86'), 'requires sparse x86-64 tools')
    def test_sparse_worker_resumes_with_its_own_stack_and_tls(self):
        from sparse import Trace
        # Both stacks return from the same syscall stub. Each wake adds
        # worker TLS (7, not main's 3) to a persistent register and publishes
        # the result to the shared futex word before waiting on that value.
        entry, stub, job, stack, data = (0x40000000 + PAGE*i for i in range(5))
        call = b'\x48\xb9' + struct.pack('<Q', stub) + b'\xff\xd1'
        pages = {
            entry: (b'\x48\x89\xfb\xbf' + struct.pack('<I', data) + bytes.fromhex('be81000000 ba01000000')
                    + call + bytes.fromhex('8b07 8903 c3')),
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
