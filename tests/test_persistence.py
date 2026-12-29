import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from controller import settings
from tests.controller_fixture import HUNT, STATUS_IDLE, STATUSES_GOING_HOME, Driver


class PersistenceTests(unittest.TestCase):
    def test_failed_or_malformed_settings_preserve_original(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(settings, "FILE", Path(folder) / "settings.json"):
            settings.save(suction_before=3)
            with patch.object(Path, "replace", side_effect=PermissionError), self.assertRaises(OSError):
                settings.save(hunt_talk="Quiet")
            self.assertEqual(settings.load(), {"suction_before": 3})
            self.assertEqual(list(Path(folder).iterdir()), [settings.FILE])
            settings.FILE.write_bytes(b"{")
            with self.assertRaises(OSError):
                settings.save(voice_output="stream")
            self.assertEqual(settings.FILE.read_bytes(), b"{")

    def setUp(self):
        self.robot = Mock(held=[])
        with patch.object(settings, "load", return_value={}):
            self.driver = Driver(self.robot, Mock(), Mock())
        self.driver.mode = HUNT
        self.driver._follower.brain.chasing = False

    def test_battery_and_missing_reading_stop_motion(self):
        for battery in (20, None):
            self.driver.mode = HUNT
            self.driver.driving = True
            self.robot.get.return_value = (STATUS_IDLE, battery, 0, 50)
            self.driver._look()
            self.assertFalse(self.driver.mode)
            self.assertFalse(self.driver.driving)
        self.assertEqual(self.robot.stop_all.call_count, 2)

    def test_manual_stop(self):
        self.assertEqual(self.driver._steer({}, "stop"), {})
        self.assertFalse(self.driver.mode)
        self.driver._follower.stop.assert_called_once()

    def test_cannot_start_on_low_battery(self):
        self.driver.mode = ""
        self.robot.get.return_value = (STATUS_IDLE, 19, 0, 60)
        self.driver._start_hunt(1)
        self.driver._follower.start.assert_not_called()

    def test_return_to_dock_is_not_cancelled(self):
        self.robot.get.return_value = (next(iter(STATUSES_GOING_HOME)), 0)
        self.driver._start({})
        self.assertFalse(self.driver.mode)
        self.robot.stop_task.assert_not_called()

    def test_start_with_enough_charge(self):
        self.driver.mode = ""
        self.robot.get.return_value = (STATUS_IDLE, 60, 0, 60)
        self.driver._start_hunt(1)
        self.driver._follower.start.assert_called_once_with(1)
