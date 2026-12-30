"""Exercise the world observer with the pinned engine and no game assets."""
import json
from pathlib import Path
import struct
import subprocess
from tempfile import TemporaryDirectory
import unittest

from capture import ENGINE, OUT, SRC, engine


class WorldTest(unittest.TestCase):
    @unittest.skipUnless((OUT / 'linux.zip').exists() or (OUT / ENGINE).exists(), 'needs cached Godot')
    def test_two_physics_steps_one_mouse_delta_and_a_spawn(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            godot = engine(root, OUT / ENGINE)
            (root / 'project.godot').write_text('''config_version=5
[application]
config/name="test"
run/main_scene="res://main.tscn"
[physics]
common/physics_ticks_per_second=120
''')
            (root / 'main.tscn').write_text('''[gd_scene format=3]
[ext_resource type="Script" path="res://move.gd" id="1"]
[sub_resource type="BoxMesh" id="2"]
[node name="Room" type="Node3D"]
[node name="Prop" type="RigidBody3D" parent="."]
freeze = true
position = Vector3(7, 0, 0)
[node name="Shape" type="MeshInstance3D" parent="Prop"]
mesh = SubResource("2")
[node name="Player" type="CharacterBody3D" parent="."]
script = ExtResource("1")
[node name="Eye" type="Camera3D" parent="Player"]
''')
            (root / 'move.gd').write_text('''extends CharacterBody3D
func _input(event):
    if event is InputEventMouseMotion:
        position.z += event.relative.x
func _physics_process(_delta):
    position.x += 1
    if Engine.get_physics_frames() == 74:
        var copy = get_node("../Prop").duplicate()
        copy.position.x = 11
        get_parent().add_child(copy)
''')
            subprocess.run([godot, '--headless', '--path', root, '--fixed-fps', '60', '--quit-after', '39',
                            '--script', SRC / 'world.gd'], cwd=root, check=True, timeout=15,
                           env=dict(HOME=root, PATH='/usr/bin:/bin', CUT_KEYS='300'))
            stage = json.loads((root / 'stage.json').read_bytes())
            data, = root.rglob('exchange')
            frames = list(struct.iter_unpack(f"<{len(stage['frame'])}f", data.read_bytes()))
            self.assertEqual([f[1] for f in frames], [35, 36, 37, 38, 39])
            first, last = frames[0], frames[-1]
            self.assertEqual((last[3]-first[3], last[5]-first[5]), (8, 12))
            props = [21 + part['slot']*12 for part in stage['world']]
            self.assertEqual([first[i+9] for i in props if first[i]], [7])
            self.assertEqual([last[i+9] for i in props if last[i]], [7, 11])
