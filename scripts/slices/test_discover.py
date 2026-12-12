import unittest

from discover import identify


def walk(z):
    def sample(t, x, y, position):
        return {'scene': 'res://room.tscn', 'bodies': {
            'Lift': [0, y, 0], 'Guard': [t, 0, t], 'Unit/Body': [x, y, position],
        }}
    return {'start': sample(0, 1, 20, 7), 'path': [{'at': sample(1, 1, 2, 7)}],
            'end': sample(8, 1.1, 0, z)}


class DiscoveryTest(unittest.TestCase):
    def test_motion_reverses_with_input(self):
        self.assertEqual(identify(walk(3), walk(10)), ('Unit/Body', 2, 4))
        self.assertEqual(identify(walk(11), walk(3)), ('Unit/Body', 2, 10))

    def test_reject_drift_no_input_and_passengers(self):
        for z in [3, 7]:
            with self.assertRaisesRegex(ValueError, 'expected one body'):
                identify(walk(3), walk(z))
        runs = [walk(3), walk(11)]
        for run in runs:
            for state in [run['start'], run['path'][0]['at'], run['end']]:
                state['bodies']['Passenger'] = state['bodies']['Unit/Body']
        with self.assertRaisesRegex(ValueError, 'Passenger'):
            identify(*runs)

    def test_reject_scene_change(self):
        run = walk(3)
        run['end']['scene'] = 'res://exit.tscn'
        with self.assertRaisesRegex(ValueError, 'scene changed'):
            identify(run, walk(11))
