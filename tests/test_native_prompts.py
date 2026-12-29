import unittest
from unittest.mock import Mock, patch

from controller import settings
from controller.robot import FORWARD, Robot, RobotError
from tests.controller_fixture import HUNT, Driver


class NativeTests(unittest.TestCase):
    def setUp(self):
        self.robot = Robot.__new__(Robot)
        self.robot.held = []
        self.robot._call = Mock(return_value={"code": 0})
        with patch.object(settings, "load", return_value={}):
            self.driver = Driver(self.robot, Mock(), Mock())

    def test_manual_preview_drops_repeat_presses(self):
        self.driver.native_prompt(10)
        self.robot._call.assert_called_once_with(
            "action", {"did": "call-2-27", "siid": 2, "aiid": 27, "in": []}, 1.0, 1
        )
        self.driver.native_prompt(11)
        self.assertEqual(self.robot._call.call_count, 1)
        self.driver.native_prompt(70)
        self.assertEqual(self.robot._call.call_count, 2)

    def test_no_prompt_during_motion_or_a_hunt(self):
        self.robot.held = [FORWARD]
        self.driver.native_prompt(5)
        self.robot.held = []
        self.driver.mode = HUNT
        self.driver._follower.brain.chasing = True
        self.driver.native_prompt(70)
        self.driver._follower.brain.chasing = False
        self.driver.native_prompt(140)
        self.driver.announce = False
        self.driver.native_prompt(210)
        self.robot._call.assert_not_called()

    def test_manual_preview_can_retry_after_error(self):
        self.robot._call.side_effect = RobotError("declined")
        self.driver.native_prompt(1)
        self.assertEqual(self.robot._call.call_count, 1)
        self.assertTrue(self.driver.prompt_error)
        self.robot._call.side_effect = None
        self.driver.native_prompt(2)
        self.assertFalse(self.driver.prompt_error)
        self.assertEqual(self.robot._call.call_count, 2)
