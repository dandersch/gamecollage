"""Build a standalone Godot 3 pack from file seeks and literal resource references."""

import argparse
from collections import deque
from fnmatch import fnmatchcase
import hashlib
import json
from pathlib import Path
import re
import struct
from tempfile import NamedTemporaryFile
from typing import NamedTuple

from region import cut_scene, move_spawn, trace_box


class Entry(NamedTuple):
    offset: int
    size: int
    digest: bytes


class Pack:
    def __init__(self, source):
        self.source = source
        self.size = source.seek(0, 2)
        source.seek(0)
        self.header = source.read(84)
        if self.header[:12] != struct.pack('<4sII', b'GDPC', 1, 3):
            raise ValueError('expected a standalone Godot 3 PCK (format 1)')
        self.entries = {}
        count, = struct.unpack('<I', source.read(4))
        for _ in range(count):
            length, = struct.unpack('<I', source.read(4))
            if not 0 < length <= 65536:
                raise ValueError('invalid resource name length')
            name = source.read(length).rstrip(b'\0').decode()
            entry = Entry(*struct.unpack('<QQ16s', source.read(32)))
            if name in self.entries or entry.offset + entry.size > self.size:
                raise ValueError(f'invalid resource: {name}')
            self.entries[name] = entry
        if any(e.offset < source.tell() for e in self.entries.values()):
            raise ValueError('resource overlaps the directory')

    def read(self, name):
        entry = self.entries[name]
        self.source.seek(entry.offset)
        data = self.source.read(entry.size)
        if hashlib.md5(data).digest() != entry.digest:
            raise ValueError(f'checksum mismatch: {name}')
        return data

    def dependencies(self, name):
        # Exported text, .import/.remap and uncompressed binary resources
        # (including GDScript bytecode strings) can all carry literal paths.
        if name.endswith(('.sample', '.mp3str', '.oggstr', '.stex', '.ttf', '.ico', '.png')):
            return
        for match in re.finditer(rb'res://[^\x00-\x1f"]+', self.read(name)):
            path = match.group().decode(errors='replace')
            for suffix in ('', '.remap', '.import'):
                if path + suffix in self.entries:
                    yield path + suffix
                    break

    def select(self, traces, scene, boundaries):
        self.source.seek(0)
        digest = hashlib.file_digest(self.source, 'sha256').hexdigest()
        offsets = set()
        for trace in traces:
            if trace['sha256'] != digest or trace['scene'] != scene:
                raise ValueError('trace belongs to a different pack or scene')
            offsets.update(trace['seeks'])
        selected = {name: None for name, entry in self.entries.items() if entry.offset in offsets}
        for required in ('res://project.binary', scene):
            if required not in selected:
                raise ValueError(f'not observed: {required}')
        queue = deque(selected)
        while queue:
            parent = queue.popleft()
            for child in self.dependencies(parent):
                if child in selected or any(fnmatchcase(child, pattern) for pattern in boundaries):
                    continue
                selected[child] = parent
                queue.append(child)
        return selected

    def write(self, selected, destination, replacements=None):
        if destination.resolve() == Path(self.source.name).resolve():
            raise ValueError('output would replace the original pack')
        replacements = replacements or {}
        paths = {}
        for name in sorted(selected):
            path = name.encode()
            paths[name] = path + bytes(-len(path) % 4)
        offset = 88 + sum(36 + len(path) for path in paths.values())
        offset += -offset % 16
        with NamedTemporaryFile(dir=destination.parent, delete=False) as output:
            temp = Path(output.name)
            try:
                output.write(self.header + struct.pack('<I', len(paths)))
                for name, path in paths.items():
                    if name in replacements:
                        payload = replacements[name]
                        entry = Entry(offset, len(payload), hashlib.md5(payload).digest())
                    else:
                        entry = self.entries[name]
                    output.write(struct.pack('<I', len(path)) + path)
                    output.write(struct.pack('<QQ16s', offset, entry.size, entry.digest))
                    offset += entry.size + (-entry.size % 16)
                output.write(bytes(-output.tell() % 16))
                for name in paths:
                    output.write(replacements[name] if name in replacements else self.read(name))
                    output.write(bytes(-output.tell() % 16))
                output.close()
                temp.replace(destination)
            finally:
                temp.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('pack', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('trace', type=Path, nargs='+')
    parser.add_argument('--boundary', action='append', default=[],
                        help='only include observed files matching this resource glob')
    parser.add_argument('--padding', type=float, help='cut Qodot geometry to the player bounds plus this margin')
    parser.add_argument('--spawn', type=float, nargs=3, help='place the Qodot player at this position')
    parser.add_argument('--compact', action='store_true', help='trim Cruelty Squad music and UI font preloads')
    args = parser.parse_args()
    traces = [json.loads(path.read_text()) for path in args.trace]
    scene = traces[0]['scene']
    replacements = {}
    region = None
    media = None
    with args.pack.open('rb') as source:
        pack = Pack(source)
        selected = pack.select(traces, scene, args.boundary)
        if args.compact:
            from cruelty import compact_media
            media = compact_media(pack, selected, traces, replacements)
        if args.padding is not None:
            box = trace_box(traces, args.padding)
            sight = {tuple(cell) for trace in traces for cell in trace.get('sight', [])}
            replacements[scene], counts = cut_scene(pack.read(scene), box, sight)
            region = {'box': box, 'visibleCells': len(sight), 'counts': counts, 'sourceBytes': pack.entries[scene].size}
        if args.spawn:
            replacements[scene] = move_spawn(replacements.get(scene) or pack.read(scene), args.spawn)
        pack.write(selected, args.output, replacements)
    report = {
        'scene': scene, 'sourceBytes': pack.size, 'outputBytes': args.output.stat().st_size,
        'spawn': args.spawn,
        'sourceCount': len(pack.entries), 'boundaries': args.boundary, 'region': region, 'media': media,
        'resources': [{'path': name, 'via': via,
                       'bytes': len(replacements[name]) if name in replacements else pack.entries[name].size}
                      for name, via in selected.items()],
    }
    args.output.with_name(args.output.name + '.json').write_text(json.dumps(report, indent=2) + '\n')
    print(f"{scene}: {len(selected)}/{len(pack.entries)} files, "
          f"{report['outputBytes']:,}/{pack.size:,} bytes")


if __name__ == '__main__':
    main()
