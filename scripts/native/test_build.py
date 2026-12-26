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
    @unittest.skipUnless(find_spec('iced_x86'), 'requires the x86-64 build tools')
    def test_remove_only_impossible_returns(self):
        import amd64
        # Only entry was observed. One branch in maybe can return, but
        # neither arm of never can if both external calls are unavailable.
        with TemporaryDirectory() as folder:
            binary = Path(folder) / 'calls.so'
            subprocess.run(['x86_64-linux-gnu-gcc', '-shared', '-nostdlib', '-x', 'assembler', '-', '-o', binary],
                           check=True, text=True, input='''
                entry: call maybe
                next:  lea callback(%rip), %rdi
                       call never
                after: ret
                maybe: test %edi, %edi
                       jz failed
                       ret
                never: test %esi, %esi
                       jz failed
                       call first@PLT
                       ret
                failed: call second@PLT
                        ret
                callback: ret
            ''')
            symbols = subprocess.check_output(['nm', '--defined-only', binary], text=True)
            pc = {name: int(addr, 16) for addr, kind, name in map(str.split, symbols.splitlines()) if kind == 't'}
            program = Program(amd64, binary, 0, [0, pc['entry']], [])
        tags = bytearray(COVER + len(program.blocks))
        tags[COVER + list(program.blocks).index(pc['entry'])] = 1
        _, kept = program.closure(tags, {'first', 'second'})
        self.assertNotIn(pc['after'], kept)
        for name in ['next', 'never', 'failed', 'callback']:
            self.assertIn(pc[name], kept)
        _, kept = program.closure(tags, {'second'})
        self.assertIn(pc['after'], kept)


class MemoryImageTest(unittest.TestCase):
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
        packed, touched, kept, total = slice_image(image, tags, base + PAGE - 2, base + PAGE + 3)
        self.assertEqual((touched, kept, total), (2, 5, 8))
        self.assertEqual(packed, struct.pack('<II', base, 3 * PAGE) + b'\1' * (PAGE - 2)
                         + bytes(5) + b'\2' * (PAGE - 3) + b'\3' * PAGE
                         + struct.pack('<II', base + 5 * PAGE, 2 * PAGE) + b'\6' * PAGE + b'\7' * PAGE)

    def test_reject_truncated_image_even_when_missing_page_is_cold(self):
        with self.assertRaises(ValueError):
            slice_image(struct.pack('<II', 256 * PAGE, PAGE) + bytes(PAGE - 1), bytes(257), 0, 0)
