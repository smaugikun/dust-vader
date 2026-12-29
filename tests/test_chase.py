import unittest
from unittest.mock import Mock

from controller.robot import FORWARD
from hunt.follow import Follower
from speech.hunt_lines import CAUGHT, GAPS, SPOTTED

SPEED = 60.0


class ChaseTests(unittest.TestCase):
    def chase(self, seconds, width=0.1):
        """What it does every 50 ms after spotting someone straight ahead."""
        brain = Mock(chasing=False, failed=False, faster=1.0)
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
            size = width(now) if callable(width) else width
            sees.person = Mock(taken=now - 0.1, x=0.0, width=size, bottom=0.5, score=0.9)
            held = follower.steer(now, SPEED, held)
            did.append(held)
        return did

    @staticmethod
    def found(brain):
        brain.chasing = True
        return iter(())

    def test_chase_starts_without_waiting_for_audio(self):
        self.assertEqual(set(self.chase(1.5)), {FORWARD})
        self.brain.say.assert_not_called()

    def test_single_reaction_after_sighting_or_approach(self):
        self.chase(5, width=0.42)
        self.brain.say.assert_called_once_with(SPOTTED)
        self.chase(5, width=lambda t: 0.1 if t < 2 else 0.42)
        self.brain.say.assert_called_once_with(CAUGHT)

    def test_talk_levels_change_only_speech_intervals(self):
        for chatty, normal, quiet in zip(GAPS["Chatty"], GAPS["Normal"], GAPS["Quiet"]):
            self.assertLess(chatty, normal)
            self.assertLess(normal, quiet)
