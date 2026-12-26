from io import BytesIO
import struct
import unittest

from build import slice_image
from lift import PAGE
from record import read_image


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
