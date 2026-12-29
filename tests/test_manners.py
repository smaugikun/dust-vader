import unittest
from unittest.mock import Mock

from follow import Follower
from hunt_lines import CAUGHT, CHARACTERS, SPOTTED
from manners import CLOSE, Manner, manner_of, perform
from robot import FORWARD, LEFT, RIGHT

SPEED = 60.0  # degrees a second


class MannerTests(unittest.TestCase):
    def test_every_gesture_ends_facing_the_same_way(self):
        for name in CHARACTERS:
            manner = manner_of(name)
            for steps in (manner.search, manner.spotted, manner.caught):
                self.assertTrue(steps, name)
                turned = 0
                for what, degrees in steps:
                    turned += degrees * {"left": -1, "right": 1}.get(what, 0)
                    self.assertLessEqual(abs(turned), 25 if steps is manner.search else 10, name)
                self.assertEqual(turned, 0, name)
            self.assertGreaterEqual(manner.search_gap, 30)
            # A shorter drive would never be noticed as stuck.
            self.assertTrue(manner.drives == 0 or manner.drives > 1.5, name)
            self.assertLessEqual(manner.close, CLOSE)

    def test_nods_only_with_room_ahead(self):
        for room in (True, False):
            moves = list(perform([("nod", 0), ("left", 30)], SPEED, lambda: room))
            self.assertEqual([button for button, _ in moves].count(FORWARD), int(room))
            self.assertEqual(moves[-1][0], LEFT)

    def test_every_character_has_its_own_movement(self):
        movements = {tuple(manner_of(name).search) for name in CHARACTERS}
        self.assertEqual(len(movements), len(CHARACTERS))

    def test_talk_levels_preserve_character_and_space_out_reactions(self):
        for name in CHARACTERS:
            chatty, normal, quiet = (manner_of(name, level) for level in ("Chatty", "Normal", "Quiet"))
            self.assertTrue(12 <= chatty.reaction_gap < normal.reaction_gap < quiet.reaction_gap)
            self.assertTrue(chatty.search_gap < normal.search_gap < quiet.search_gap)
            for profile in (chatty, quiet):
                self.assertEqual(
                    profile._replace(search_gap=normal.search_gap, reaction_gap=normal.reaction_gap), normal
                )


class ChaseTests(unittest.TestCase):
    def chase(self, manner, seconds, width=0.1, seen=lambda now: True):
        """What it does every 50 ms after spotting someone straight ahead."""
        brain = Mock(chasing=False, failed=False, faster=1.0)
        brain.manner.return_value = manner
        brain.speaking.return_value = False
        brain.stalled.return_value = False
        brain.moves.side_effect = lambda *_: self.found(brain)
        self.brain = brain
        sees = Mock(person=None)
        follower = Follower(sees, Mock(), brain)
        follower.start(0.0)
        did, held = [], None
        for tick in range(1, int(seconds * 20)):
            now = 1 + tick / 20
            if seen(now):
                size = width(now) if callable(width) else width
                sees.person = Mock(taken=now - 0.1, x=0.0, width=size, bottom=0.5, score=0.9)
            held = follower.steer(now, SPEED, held)
            did.append(held)
        return did

    @staticmethod
    def found(brain):
        brain.chasing = True
        return iter(())

    def test_every_character_pursues_immediately_without_talking(self):
        for name in CHARACTERS:
            did = self.chase(manner_of(name), 1.5)
            self.assertEqual(set(did), {FORWARD}, name)
            self.brain.say.assert_not_called()

    def test_only_one_reaction_when_already_close_or_after_pursuit(self):
        manner = Manner(spotted=[("left", 8)], caught=[("right", 8)])
        self.assertIn(LEFT, self.chase(manner, 5, width=0.42))
        self.brain.say.assert_called_once_with(SPOTTED)
        self.assertIn(RIGHT, self.chase(manner, 5, width=lambda t: 0.1 if t < 2 else 0.42))
        self.brain.say.assert_called_once_with(CAUGHT)

    def test_walking_away_interrupts_a_gesture(self):
        did = self.chase(Manner(spotted=[("wait", 5)]), 3, width=lambda t: 0.42 if t < 3 else 0.1)
        self.assertEqual(did[-1], FORWARD)

    def test_gestures_cannot_fake_a_sighting(self):
        self.chase(Manner(spotted=[("wait", 5)]), 5, width=0.42, seen=lambda now: now < 3)
        self.assertTrue(self.brain.lost.called)

    def test_rests_between_drives(self):
        did = self.chase(Manner(drives=2.0, rests=1.0), 8)
        self.assertGreater(did.count(FORWARD), 80)
        self.assertGreater(did[did.index(FORWARD) :].count(None), 30)

    def test_plain_manner_never_rests(self):
        did = self.chase(Manner(), 5)
        self.assertNotIn(None, did[did.index(FORWARD) :])

    def test_keeps_its_distance(self):
        self.assertIn(FORWARD, self.chase(Manner(), 3, width=0.2))
        self.assertNotIn(FORWARD, self.chase(Manner(close=0.22), 3, width=0.2))


if __name__ == "__main__":
    unittest.main()
