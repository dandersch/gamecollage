import unittest

from compile import check


def run(start=(1, 2, 3), end=(3, 2, 5), entry='example', tick=65):
    return {'start': {'scene': entry, 'tick': 20, 'position': start},
            'end': {'scene': entry, 'tick': tick, 'position': end}}


class ComparisonTest(unittest.TestCase):
    def test_allow_different_distances_in_the_same_direction(self):
        check('example', run(), run(end=(11, 2, 13)))

    def test_do_not_accept_a_silent_or_wrong_mission(self):
        for stage, change in [('start', {'mission': 0}), ('end', {'music': ['hq.ogg']}),
                              ('end', {'error': 'Missing music'})]:
            candidate = run()
            candidate[stage].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                check('example', run(), candidate)

    def test_do_not_accept_a_working_but_wrong_scene(self):
        for change in (dict(start=(0, 2, 3)), dict(end=(1, 2, 3)), dict(end=(-1, 2, 1)),
                       dict(entry='other'), dict(tick=20)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                check('example', run(), run(**change))
