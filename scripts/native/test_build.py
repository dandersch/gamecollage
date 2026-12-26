import struct
import unittest

from build import slice_image
from rv64 import PAGE


class MemoryImageTest(unittest.TestCase):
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
