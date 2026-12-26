"""Exercise the real kernel page cache and mapping faults, not mocked reads."""

import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


@unittest.skipUnless(os.access('/dev/fuse', os.R_OK | os.W_OK) and importlib.util.find_spec('fusepy'),
                     'needs Linux FUSE and python3-fusepy')
class TraceTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / 'game'
        self.source.mkdir()
        self.page = os.sysconf('SC_PAGE_SIZE')
        self.file = self.source / 'level.pak'
        self.file.write_bytes(b'A' * self.page + b'B' * self.page + b'H' * (30*self.page) + b'tail')
        (self.source / 'duplicate').write_bytes(b'A' * self.page)
        (self.source / 'unused').write_bytes(b'not needed')

    def trace(self, *args, script, success=True):
        result = subprocess.run([sys.executable, Path(__file__).with_name('tracefs.py'), *args,
                                 '--', sys.executable, '-c', script, '{root}'], cwd=self.root,
                                timeout=15, text=True, capture_output=True)
        self.assertEqual(result.returncode == 0, success, result.stderr)
        return result.stderr

    def test_sparse_replay_and_extension(self):
        first = '''
import mmap, os, sys
from pathlib import Path
root = Path(sys.argv[1])
assert sorted(os.listdir(root)) == ['duplicate', 'level.pak', 'unused']
assert (root / 'unused').stat().st_size == 10
with (root / 'level.pak').open('rb') as f:
    assert os.pread(f.fileno(), 3, mmap.PAGESIZE - 1) == b'ABB'
    mapping = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
assert mapping[-4:] == b'tail'
assert (root / 'duplicate').read_bytes() == b'A' * mmap.PAGESIZE
'''
        next_route = '''
import errno, mmap, os, sys
with open(os.environ['SLICE_ROOT'] + '/level.pak', 'rb') as f:
    assert f.read(1) == b'A'
    try:
        assert os.pread(f.fileno(), 2, 17*mmap.PAGESIZE) == b'HH'
    except OSError as error:
        assert error.errno == errno.EIO
        sys.exit(0)  # Even a game that ignores a failed read must fail verification.
'''
        self.trace('record', 'game', 'first', script=first)
        self.assertEqual((self.root / 'first/pages.bin').stat().st_size, 2*self.page + 4)
        error = self.trace('replay', 'first', script=next_route, success=False)
        self.assertIn(f'/level.pak [{17*self.page}, {18*self.page})', error)
        self.trace('record', '--include', 'first', 'game', 'both', script=next_route)
        self.source.rename(self.root / 'hidden')
        self.trace('replay', 'both', script=first)
        self.trace('replay', 'both', script=next_route)

    def test_stale_page_cannot_poison_another_run(self):
        read = "import sys; open(sys.argv[1] + '/level.pak', 'rb').read(1)"
        self.trace('record', 'game', 'first', script=read)
        with self.file.open('r+b') as file:
            file.write(b'X')
        error = self.trace('record', '--include', 'first', 'game', 'both', script=read, success=False)
        self.assertIn('Stale page', error)
        self.assertFalse((self.root / 'both').exists())
