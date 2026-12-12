import re
import struct
import unittest

from region import Region, cut_scene, move_spawn, trace_box


class RegionTest(unittest.TestCase):
    def test_distant_sight_cell_keeps_crossing_faces_and_one_neighbor(self):
        region = Region([(-1, 1)] * 3, [(-5, 0, 9)])
        self.assertTrue(region.intersects([(0, 0, 0)]))
        self.assertTrue(region.intersects([(-36, 0, 0), (-36, 0, 95)]))
        self.assertTrue(region.intersects([(-47.9, 0, 72)]))
        self.assertFalse(region.intersects([(-48.1, 0, 72)]))
        self.assertFalse(region.intersects([(36, 0, 72)]))

    def test_only_player_translation_changes(self):
        player = (b'[node name="entity_2_Player" parent="QodotMap" instance=ExtResource( 12 )]\n'
                  b'transform = Transform( 0, 0, -1, 0, 1, 0, 1, 0, 0, 5, 7, 9 )\n')
        bystander = player.replace(b'_Player', b'_Civilian')
        self.assertEqual(move_spawn(player + bystander, [-3, 0, 1.5]),
                         player.replace(b'5, 7, 9', b'-3, 0, 1.5') + bystander)
        for data in [bystander, player * 2]:
            with self.assertRaisesRegex(ValueError, 'one Qodot'):
                move_spawn(data, [-3, 0, 1.5])

    def test_union_extends_each_axis_and_rejects_untracked_runs(self):
        first = {'bounds': [[-3, 2, 1], [1, 2, 3]]}
        last = {'bounds': [[0, -1, 2], [7, 1, 9]]}
        self.assertEqual(trace_box([first, last], 2), [(-5, 9), (-3, 4), (-1, 11)])
        with self.assertRaises(ValueError):
            trace_box([first, {}], 2)

    def test_crossing_triangle_survives_with_attributes_winding_and_collision(self):
        # No vertex lies inside the box. The first face is outside, the second
        # crosses it. The last 12 bytes of each vertex identify its attributes.
        points = [(8, 0, 7), (4, 0, 0), (7, 0, 8), (-4, 0, 0), (0, 0, 3)]
        records = [struct.pack('<3f', *p) + bytes([i]) * 12 for i, p in enumerate(points)]
        data = ', '.join(map(str, b''.join(records)))
        text = f'''[gd_scene format=2]
[sub_resource type="ArrayMesh" id=1]
surfaces/0 = {{
"array_data": PoolByteArray( {data} ),
"array_index_data": PoolByteArray( 0, 0, 1, 0, 2, 0, 4, 0, 1, 0, 3, 0 ),
"format": 97559,
"index_count": 6,
"primitive": 4,
"vertex_count": 5
}}
[sub_resource type="ConvexPolygonShape" id=2]
points = PoolVector3Array( 0, 0, 0, 1, 1, 1 )
[sub_resource type="ConvexPolygonShape" id=3]
points = PoolVector3Array( 5, 0, 0, 6, 1, 1 )
[sub_resource type="NavigationMesh" id=4]
vertices = PoolVector3Array( 8, 0, 7, 4, 0, 0, 7, 0, 8, -4, 0, 0, 0, 0, 3 )
polygons = [ PoolIntArray( 0, 1, 2 ), PoolIntArray( 4, 1, 3 ) ]
[node name="NavigationMeshInstance" type="NavigationMeshInstance" parent="."]
navmesh = SubResource( 4 )
[node name="entity_0_mesh_instance" type="MeshInstance" parent="QodotMap/entity_0_worldspawn"]
mesh = SubResource( 1 )
[node name="inside" type="CollisionShape" parent="QodotMap/entity_0_worldspawn"]
shape = SubResource( 2 )
[node name="outside" type="CollisionShape" parent="QodotMap/entity_0_worldspawn"]
shape = SubResource( 3 )
[node name="distant" parent="QodotMap" instance=ExtResource( 1 )]
transform = Transform( 1, 0, 0, 0, 1, 0, 0, 0, 1, 3, 0, 0 )
[node name="child" parent="QodotMap/distant"]
'''
        output, counts = cut_scene(text.encode(), [(-1, 1)] * 3)
        result = output.decode()
        self.assertEqual(counts, {'triangles': [2, 1], 'brushes': [2, 1], 'entities': [1, 0], 'polygons': [2, 1]})
        payload, indices = [bytes(map(int, x.split(','))) for x in re.findall(r'PoolByteArray\( ([^)]+)\)', result)]
        self.assertEqual(payload, records[4] + records[1] + records[3])
        self.assertEqual(indices, struct.pack('<3H', 0, 1, 2))
        self.assertIn('polygons = [ PoolIntArray( 0, 1, 2 ) ]', result)
        self.assertIn('name="inside"', result)
        self.assertNotRegex(result, r'outside|id=3|distant|child')
        with self.assertRaisesRegex(ValueError, 'format'):
            cut_scene(text.replace('97559', '777').encode(), [(-1, 1)] * 3)
