import hashlib
from pathlib import Path
import struct
import tempfile
import unittest

from cruelty import compact_media
from godot import Pack


class PackTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.source = Path(temp.name) / 'fixture.pck'
        self.output = Path(temp.name) / 'slice.pck'
        self.scene = 'res://maps/start.tscn'
        self.data = {
            'res://project.binary': b'\x00res://logic.gd\x00',
            self.scene: b'path="res://art.png"',
            'res://logic.gd.remap': b'path="res://logic.gdc"',
            'res://logic.gdc': b'res://maps/next.tscn\x00res://logic.gd\x00',
            'res://maps/next.tscn': b'not for this scene',
            'res://art.png.import': b'path="res://.import/art.stex"',
            'res://.import/art.stex': b'pixels',
            'res://maps/extra.tscn': b'observed dynamically',
        }
        # Lay out the source at fixed strides, independently of the repacker.
        with self.source.open('wb') as f:
            f.write(struct.pack('<4s4I64xI', b'GDPC', 1, 3, 5, 2, len(self.data)))
            for index, (name, data) in enumerate(self.data.items(), 1):
                f.write(struct.pack('<I32sQQ16s', 32, name.encode(), index * 1024,
                                    len(data), hashlib.md5(data).digest()))
            for index, data in enumerate(self.data.values(), 1):
                f.seek(index * 1024)
                f.write(data)
        self.trace = {'sha256': hashlib.sha256(self.source.read_bytes()).hexdigest(),
                      'seeks': [1024, 2048], 'scene': self.scene}

    def test_union_closure_and_repack(self):
        later = dict(self.trace, seeks=[8192])
        with self.source.open('rb') as f:
            pack = Pack(f)
            selected = pack.select([self.trace, later], self.scene, ['res://maps/*'])
            self.assertEqual(selected['res://logic.gdc'], 'res://logic.gd.remap')
            self.assertIsNone(selected['res://maps/extra.tscn'])
            pack.write(selected, self.output)
        self.source.unlink()
        with self.output.open('rb') as f:
            pack = Pack(f)
            self.assertEqual(set(pack.entries), self.data.keys() - {'res://maps/next.tscn'})
            for name, entry in pack.entries.items():
                self.assertEqual(entry.offset % 16, 0)
                self.assertEqual(pack.read(name), self.data[name])
        self.assertNotIn(b'not for this scene', self.output.read_bytes())

    def test_changed_scene_size_rebases_following_resources(self):
        with self.source.open('rb') as f:
            Pack(f).write(self.data, self.output, {self.scene: b'cut'})
        with self.output.open('rb') as f:
            output = Pack(f)
            self.assertEqual({name: output.read(name) for name in output.entries},
                             self.data | {self.scene: b'cut'})

    def test_compact_keeps_either_trace_and_non_manager_references(self):
        songs = [f'res://Sfx/Music/{s}.ogg' for s in ('first', 'second', 'radio', 'unused')]
        data = {'res://Entities/Game_Manager.gdc': '\0'.join(songs).encode(),
                self.scene: songs[2].encode()}
        for i, song in enumerate(songs):
            data[song + '.import'] = f'path="res://{i}.oggstr"'.encode()
            data[f'res://{i}.oggstr'] = song.encode()
        with self.source.open('rb') as f:
            Pack(f).write(data, self.output, data)
        with self.output.open('rb') as f:
            selected, replacements = dict.fromkeys(data), {}
            pack = Pack(f)
            with self.assertRaisesRegex(ValueError, 'music'):
                compact_media(pack, selected, [{}], replacements)
            compact_media(pack, selected, [{'music': [song]} for song in songs[:2]], replacements)
            pack.write(selected, self.source, replacements)
        with self.source.open('rb') as f:
            pack = Pack(f)
            for i in range(3):
                self.assertEqual(pack.read(f'res://{i}.oggstr'), songs[i].encode())
            self.assertNotIn('res://3.oggstr', pack.entries)
            stub, = pack.dependencies(songs[3] + '.import')
            self.assertIn(b'collage:omitted', pack.read(stub))

    def test_reject_wrong_trace_and_incomplete_boot(self):
        with self.source.open('rb') as f:
            pack = Pack(f)
            for bad in [dict(sha256='old'), dict(scene='wrong'), dict(seeks=[1024])]:
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    pack.select([dict(self.trace, **bad)], self.scene, [])
            with self.assertRaises(ValueError):
                pack.write(self.data, self.source)

    def test_corrupt_resource_does_not_replace_last_good_build(self):
        self.output.write_bytes(b'previous')
        with self.source.open('r+b') as f:
            f.seek(2048)
            f.write(b'x')
            with self.assertRaisesRegex(ValueError, 'checksum'):
                Pack(f).write(self.data, self.output)
        self.assertEqual(self.output.read_bytes(), b'previous')
