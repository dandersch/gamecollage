"""Record the pages a Linux game reads, then run it from only those pages."""

import argparse
import errno
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import threading

from fusepy import FUSE, FuseOSError, Operations


def inventory(root):
    # Keep the namespace even for unread files. A game can choose its level
    # by enumerating a directory or checking for an optional expansion.
    if not root.is_dir():
        raise NotADirectoryError(root)
    files = {}
    for path in [root, *root.rglob('*')]:
        info = path.lstat()
        name = '/' if path == root else '/' + str(path.relative_to(root))
        if stat.S_ISDIR(info.st_mode):
            files[name] = None
        elif stat.S_ISREG(info.st_mode):
            files[name] = dict(size=info.st_size, mtime=info.st_mtime_ns,
                               executable=bool(info.st_mode & 0o111), pages={})
        else:
            raise ValueError(f'Expected regular files and directories, found {path}')
    return files


class TraceFS(Operations):
    use_ns = True

    def __init__(self, files, page_size, data, source=None):
        self.files, self.page_size, self.data, self.source = files, page_size, data, source
        self.directories = {name: [] for name, entry in files.items() if entry is None}
        for name in files:
            if name != '/':
                parent, _, child = name.rpartition('/')
                self.directories[parent or '/'].append(child)
        self.offsets = {}
        self.read_bytes = 0
        self.failed = False
        self.status = 1

    def getattr(self, path, fh=None):
        if path not in self.files:
            raise FuseOSError(errno.ENOENT)
        file = self.files[path]
        if file is None:
            return dict(st_mode=stat.S_IFDIR | 0o555, st_nlink=2)
        return dict(st_mode=stat.S_IFREG | (0o555 if file['executable'] else 0o444),
                    st_size=file['size'], st_mtime=file['mtime'], st_nlink=1)

    def readdir(self, path, fh):
        return ['.', '..', *self.directories[path]]

    def open(self, path, flags):
        if flags & os.O_ACCMODE != os.O_RDONLY:
            raise FuseOSError(errno.EROFS)
        if self.source is None:
            return self.data.fileno()
        try:
            return os.open(self.source / path[1:], os.O_RDONLY | os.O_NOFOLLOW)
        except OSError:
            self.failed = True
            raise

    def release(self, path, fh):
        if self.source is not None:
            os.close(fh)

    def store(self, file, key, page):
        digest = hashlib.sha256(page).digest()
        if digest not in self.offsets:
            self.offsets[digest] = self.data.tell()
            self.data.write(page)
        pos = self.offsets[digest]
        if file['pages'].setdefault(key, pos) != pos:
            raise OSError(errno.EIO, 'source changed')

    def include(self, package):
        # A package from a different release can have identical paths and
        # sizes. Compare every previously retained byte before adding a route.
        prior = json.loads((package / 'manifest.json').read_text())
        if prior['pageSize'] != self.page_size or prior['files'].keys() != self.files.keys():
            raise ValueError('Incompatible page size or directory tree')
        with (package / 'pages.bin').open('rb') as data:
            for path, file in self.files.items():
                old = prior['files'][path]
                if file is None and old is None:
                    continue
                if not file or not old or file['size'] != old['size'] or file['executable'] != old['executable']:
                    raise ValueError(f'Incompatible source: {path}')
                if not old['pages']:
                    continue
                with (self.source / path[1:]).open('rb') as original:
                    for key, pos in old['pages'].items():
                        start = int(key)
                        length = min(self.page_size, file['size'] - start)
                        page = os.pread(data.fileno(), length, pos)
                        if len(page) != length or page != os.pread(original.fileno(), length, start):
                            raise ValueError(f'Stale page: {path} at {start}')
                        self.store(file, key, page)

    def read(self, path, size, offset, fh):
        # The kernel can coalesce pages, invalidate them on close, or fault
        # a mapped file long after the application closed its descriptor.
        file = self.files[path]
        end = min(offset + size, file['size'])
        if offset >= end:
            return b''
        result = bytearray()
        for start in range(offset - offset % self.page_size, end, self.page_size):
            length = min(self.page_size, file['size'] - start)
            key = str(start)
            try:
                if self.source is None:
                    if key not in file['pages']:
                        raise OSError(errno.EIO, 'uncaptured page')
                    page = os.pread(fh, length, file['pages'][key])
                else:
                    page = os.pread(fh, length, start)
                    self.store(file, key, page)
                if len(page) != length:
                    raise OSError(errno.EIO, 'short page')
            except OSError as error:
                # A client can swallow EIO or fall back to a placeholder.
                # Reject the entire run even when it exits successfully.
                if not self.failed:
                    print(f'tracefs: {path} [{start}, {start+length}): {error}', file=sys.stderr, flush=True)
                self.failed = True
                raise
            result.extend(page[max(0, offset-start):end-start])
        self.read_bytes += len(result)
        return bytes(result)

    def init(self, path):
        # Launch only once the kernel has established the connection.
        self.worker.start()

    def run(self, command):
        unmount = shutil.which('fusermount3') or shutil.which('fusermount')
        if not unmount:
            raise RuntimeError('Install fusermount before running tracefs')
        with tempfile.TemporaryDirectory(prefix='tracefs-') as mount:
            def launch():
                try:
                    args = [arg.replace('{root}', mount) for arg in command]
                    self.status = subprocess.run(args, env=dict(os.environ, SLICE_ROOT=mount)).returncode
                except OSError as error:
                    print(f'tracefs: {error}', file=sys.stderr)
                finally:
                    subprocess.run([unmount, '-uz', mount], check=True)

            self.worker = threading.Thread(target=launch)
            # Keep the page cache for mmap, but do not profile speculative
            # readahead. Serialize callbacks so all processes share one index.
            FUSE(self, mount, foreground=True, nothreads=True, ro=True, max_readahead=0)
            self.worker.join()
        if self.failed or self.status:
            raise SystemExit(self.status if self.status > 0 else 1)
        if not self.read_bytes:
            raise ValueError('No reads through the mount. Point the game at {root}.')


def record(source, output, command, include):
    if output.exists() or output.is_relative_to(source):
        raise ValueError('Choose a new output directory outside the source tree')
    files = inventory(source)
    page_size = os.sysconf('SC_PAGE_SIZE')
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        folder = Path(tmp)
        with (folder / 'pages.bin').open('wb') as data:
            fs = TraceFS(files, page_size, data, source)
            if include:
                fs.include(include)
            fs.run(command)
        manifest = dict(pageSize=page_size, files=files)
        (folder / 'manifest.json').write_text(json.dumps(manifest, separators=(',', ':')))
        entries = [f for f in files.values() if f]
        touched = [f for f in entries if f['pages']]
        total = sum(f['size'] for f in entries)
        used = sum(min(page_size, f['size'] - int(p)) for f in touched for p in f['pages'])
        packed = sum(p.stat().st_size for p in folder.iterdir())
        folder.rename(output)
        print(f'tracefs: read {len(touched)}/{len(entries)} files, {used}/{total} bytes; '
              f'{packed} bytes with index after deduplication', file=sys.stderr)


def main():
    parser = argparse.ArgumentParser(description=__doc__, epilog='Use {root} in arguments or $SLICE_ROOT in the child.')
    modes = parser.add_subparsers(dest='mode', required=True)
    capture = modes.add_parser('record')
    capture.add_argument('--include', type=Path, help='also keep pages from an earlier package')
    capture.add_argument('source', type=Path)
    for mode in (capture, modes.add_parser('replay')):
        mode.add_argument('package', type=Path)
        mode.add_argument('command', nargs=argparse.REMAINDER)
    args = parser.parse_args()
    if not args.command:
        parser.error('expected a command after the package')
    if args.mode == 'record':
        record(args.source.resolve(strict=True), args.package.resolve(), args.command, args.include)
    else:
        manifest = json.loads((args.package / 'manifest.json').read_text())
        with (args.package / 'pages.bin').open('rb') as data:
            TraceFS(manifest['files'], manifest['pageSize'], data).run(args.command)


if __name__ == '__main__':
    main()
