import unittest
from unittest.mock import Mock, patch

import settings
from tests.controller_fixture import drive
from controls import CANCEL, HOME, HUNT, STOP, TURN_AROUND
from robot import FORWARD, LEFT, NoAnswer, Refused

GO = {FORWARD: 1.0}
CHARGED, BUSY, IDLE, REMOTE = 9, 14, 1, 8


class DockTests(unittest.TestCase):
    def setUp(self):
        self.now = 1000.0
        self.status, self.battery, self.charging = CHARGED, 100, 1
        self.robot = Mock(held=[])
        self.levels = {drive.SUCTION: 3, drive.CARPET_BOOST: False}
        self.robot.set.side_effect = self.levels.__setitem__
        self.robot.get.side_effect = self.read
        self.robot.enter_remote.side_effect = lambda: setattr(self, "status", REMOTE)
        self.robot.press.side_effect = lambda button, **_: (
            button in self.robot.held or self.robot.held.append(button)
        )
        self.robot.stop_all.side_effect = self.halt
        self.saved = {}
        self.enterContext(patch.object(settings, "load", side_effect=lambda: dict(self.saved)))
        saving = patch.object(settings, "save", side_effect=lambda **new: self.saved.update(new))
        saving.start()
        self.addCleanup(saving.stop)
        self.follower = Mock(ready=True, gave_up="")
        self.follower.brain.floor = None
        self.follower.steer.return_value = None
        with patch.object(settings, "load", return_value={}):
            self.driver = drive.Driver(self.robot, Mock(), self.follower)
        clock = patch.object(drive.time, "monotonic", side_effect=lambda: self.now)
        clock.start()
        self.addCleanup(clock.stop)

    def read(self, *properties, **_):
        known = {
            drive.STATUS: self.status,
            drive.BATTERY: self.battery,
            drive.CHARGING: self.charging,
            drive.VOLUME: 95,
            **self.levels,
        }
        return [known[p] for p in properties]

    def run_for(self, seconds, wanted=None, command=""):
        self.driver.update(wanted or {}, command)
        for _ in range(int(seconds * 10)):
            self.now += 0.1
            self.driver.update(wanted or {})

    def halt(self):
        self.robot.held.clear()
        self.status = CHARGED if self.charging == 1 else IDLE
        return True

    def roll_out(self):
        self.charging = 2

    def test_departure_has_no_overlay_before_follower_starts(self):
        self.run_for(0.5, command=HUNT)
        self.assertEqual(self.driver.sees(self.now), ("", []))
        self.follower.marks.assert_not_called()
        self.follower.start.assert_not_called()

    def test_hunt_departure_requires_current_camera_and_battery(self):
        for battery, camera in ((None, True), (20, True), (100, False)):
            with self.subTest(battery=battery, camera=camera):
                self.setUp()
                self.run_for(0.5, command=HUNT)
                self.battery, self.follower.ready = battery, camera
                self.run_for(0.5)
                self.assertFalse(self.robot.held)
                self.assertFalse(self.driver.mode)
                self.follower.start.assert_not_called()

    def test_departure_release_forward_with_turn_held_stops(self):
        self.run_for(0.6, GO)
        self.driver.update({LEFT: 1.0})
        self.robot.stop_all.assert_called_once()
        self.assertFalse(self.robot.held)

    def test_unconfirmed_stop_requires_another_stop_before_commands(self):
        self.robot.stop_all.side_effect = lambda: False
        self.driver.update({}, STOP)
        self.driver.update({})
        self.driver.update({}, HOME)
        self.driver.update(GO)
        self.robot.go_home.assert_not_called()
        self.robot.enter_remote.assert_not_called()
        self.assertTrue(self.driver.stop_unconfirmed)
        self.robot.stop_all.side_effect = self.halt
        self.driver.update({}, STOP)
        self.assertFalse(self.driver.stop_unconfirmed)

    def test_stop_interrupts_slow_remote_transition(self):
        self.status, self.charging = IDLE, 2
        self.robot.enter_remote.side_effect = None
        with patch.object(drive.time, "sleep", side_effect=AssertionError("blocked input")):
            self.driver.update(GO)
            self.driver.update(GO, STOP)
        self.robot.stop_all.assert_called_once()
        self.robot.press.assert_not_called()

    def test_volume_readback_during_departure(self):
        self.run_for(0.5, GO)
        self.levels[drive.VOLUME] = 38
        self.run_for(0.5, GO)
        self.assertEqual(self.driver.volume, 38)

    def test_hunt_starts_only_once_clear_of_the_dock(self):
        self.run_for(1, command=HUNT)
        self.assertEqual(self.robot.held, [FORWARD])
        self.assertEqual(self.driver.mode, HUNT)
        self.roll_out()
        self.run_for(1.5)
        self.follower.start.assert_not_called()
        self.run_for(2)
        self.robot.stop_all.assert_called_once()
        self.follower.start.assert_called_once()
        self.follower.steer.assert_called()

    def test_play_mode_is_temporary_and_locked_through_departure_and_hunt(self):
        self.assertFalse(self.driver.pounce)
        self.driver.toggle_patrol_mode()
        self.assertEqual(self.saved, {})
        self.run_for(1, command=HUNT)
        self.driver.toggle_patrol_mode()
        self.roll_out()
        self.run_for(3)
        self.assertIs(self.follower.pounce, True)
        self.driver.toggle_patrol_mode()
        self.assertTrue(self.driver.pounce)
        self.driver.update({}, STOP)
        self.driver.toggle_patrol_mode()
        self.assertFalse(self.driver.pounce)

    def test_driving_forward_goes_on_after_leaving(self):
        self.run_for(1, GO)
        self.assertEqual(self.driver.moving(), "leaving dock")
        self.roll_out()
        self.run_for(4, GO)
        self.robot.enter_remote.assert_called_once()
        self.robot.stop_all.assert_not_called()
        self.assertEqual((self.driver.driving, self.robot.held), (True, [FORWARD]))
        self.run_for(0.2, {LEFT: 1.0})
        self.assertIn(LEFT, self.robot.held)

    def test_pounce_releases_forward_before_blocking_status_poll(self):
        self.driver.mode = HUNT
        self.driver.pounce = self.driver.driving = self.follower.pouncing = True
        self.status, self.charging = REMOTE, 2
        self.follower.steer.return_value = FORWARD
        self.driver.update({})
        self.robot.get.assert_not_called()
        self.assertIn(FORWARD, self.robot.held)
        self.follower.steer.return_value = None
        self.follower.pouncing = False
        self.robot.lift.side_effect = self.robot.held.remove
        self.driver.update({})
        self.robot.get.assert_called_once()
        self.assertFalse(self.robot.held)

    def test_does_not_turn_while_leaving(self):
        self.run_for(1, {FORWARD: 1.0, LEFT: 1.0})
        self.assertEqual(self.robot.held, [FORWARD])

    def test_suction_is_quiet_while_driving_and_put_back_at_home(self):
        self.run_for(1, GO)
        self.robot.set.assert_called_once_with(drive.SUCTION, drive.SUCTION_SILENT)
        self.assertEqual(self.saved, {"suction_before": 3})
        with patch.object(settings, "load", return_value=self.saved):
            self.driver.update({}, HOME)
        self.robot.set.assert_called_with(drive.SUCTION, 3)
        self.assertEqual(self.saved, {"suction_before": None})

    def test_drives_even_if_the_suction_stays(self):
        self.robot.set.side_effect = NoAnswer("nothing")
        self.run_for(1, GO)
        self.assertEqual(self.robot.held, [FORWARD])
        self.assertEqual(self.driver.fan_status, "Fan above low")

    def test_remote_resets_fan_and_boost_without_losing_originals(self):
        self.status, self.charging = IDLE, 2
        self.levels[drive.CARPET_BOOST] = True

        def reset():
            self.status = REMOTE
            self.levels.update({drive.SUCTION: 4, drive.CARPET_BOOST: True})

        self.robot.enter_remote.side_effect = reset
        self.run_for(0.3, GO)
        self.assertEqual(self.levels, {drive.SUCTION: 1, drive.CARPET_BOOST: False})
        self.assertEqual(self.driver.fan_status, "Fan low")
        self.driver.update({}, HOME)
        self.assertEqual(self.levels, {drive.SUCTION: 3, drive.CARPET_BOOST: True})

    def test_unknown_boost_untouched_and_restore_retry_keeps_only_failed_setting(self):
        self.levels[drive.CARPET_BOOST] = None
        self.run_for(1, GO)
        self.robot.set.assert_called_once_with(drive.SUCTION, 1)
        self.robot.set.side_effect = NoAnswer("nothing")
        self.driver.update({}, HOME)
        self.assertEqual(self.saved, {"suction_before": 3})
        self.robot.set.side_effect = self.levels.__setitem__
        self.driver.restore_suction()
        self.assertEqual(self.levels[drive.SUCTION], 3)

    def test_volume_has_limits(self):
        self.driver.change_volume(10)
        self.robot.set.assert_called_once_with(drive.VOLUME, 100)
        self.assertEqual(self.driver.message, "Volume 100%.")

    def test_volume_is_remembered_for_the_window(self):
        self.driver.read_volume()
        self.assertEqual(self.driver.volume, 95)
        self.driver.change_volume(-10)
        self.assertEqual(self.driver.volume, 85)
        self.robot.get.side_effect = NoAnswer("nothing")
        self.driver.change_volume(-10)
        self.assertIsNone(self.driver.volume)

    def test_volume_reflects_robot_after_write_and_external_change(self):
        self.robot.set.side_effect = None
        self.driver.set_volume(100)
        self.assertEqual(self.driver.volume, 95)
        self.levels[drive.VOLUME] = 23
        self.driver._look()
        self.assertEqual(self.driver.volume, 23)

    def hunt_off_the_dock(self):
        self.run_for(1, command=HUNT)
        self.roll_out()
        self.run_for(3)
        self.follower.start.assert_called_once()
        self.robot.stop_all.reset_mock()

    def test_stop_ends_a_hunt_and_a_held_key_does_not_restart_it(self):
        self.hunt_off_the_dock()
        self.follower.steer.return_value = FORWARD
        self.run_for(0.5)
        self.driver.update(GO, STOP)
        self.robot.stop_all.assert_called_once()
        self.follower.stop.assert_called_once()
        self.robot.stop_task.assert_not_called()  # idle now, nothing else to end
        self.assertEqual(
            (self.driver.mode, self.driver.driving, self.driver.message), ("", False, "Stopped.")
        )
        self.robot.enter_remote.reset_mock()
        self.run_for(1, GO)
        self.robot.enter_remote.assert_not_called()
        self.assertEqual(self.robot.held, [])

    def test_stop_ends_the_way_home(self):
        self.status, self.charging = 6, 2
        self.robot.stop_all.side_effect = lambda: True
        self.driver.update({}, HOME)
        self.driver.update({}, STOP)
        self.robot.stop_task.assert_called_once()
        self.assertEqual(self.driver._home_by, 0.0)
        self.assertEqual(self.driver.message, "Stopped.")

    def test_stop_ends_leaving_the_dock(self):
        self.run_for(1, GO)
        self.driver.update(GO, STOP)
        self.assertEqual((self.driver.moving(), self.robot.held), ("-", []))
        self.roll_out()
        self.run_for(1, GO)
        self.robot.enter_remote.assert_called_once()

    def test_stop_is_sent_even_when_it_seems_still(self):
        self.status, self.charging = IDLE, 2
        self.driver.update({}, STOP)
        self.robot.stop_all.assert_called_once()
        self.robot.stop_task.assert_not_called()
        self.robot.stop_all.side_effect = lambda: False
        self.driver.update({}, STOP)
        self.assertTrue(self.driver.message.startswith("NO ANSWER"))
        self.robot.get.side_effect = NoAnswer("nothing")
        self.robot.stop_all.side_effect = lambda: True
        self.driver.update({}, STOP)
        self.assertTrue(self.driver.message.startswith("NO ANSWER"))

    def test_window_passes_stop_on_even_when_not_in_front(self):
        window = drive.Window.__new__(drive.Window)  # no SDL window offline
        window.in_front = lambda: False
        window._command, window._was_in_front = STOP, False
        self.assertEqual(window.command(), STOP)
        self.assertEqual(window.command(), "")

    def test_letting_go_stops_it(self):
        self.run_for(1, GO)
        self.run_for(0.2)
        self.robot.stop_all.assert_called_once()
        self.assertEqual((self.driver.message, self.robot.held), ("Stopped leaving the dock.", []))
        self.run_for(1)
        self.robot.enter_remote.assert_called_once()

    def test_stop_home_steering_and_closing_end_a_hunt_departure(self):
        for name, act in {
            "stop": lambda: self.driver.update({}, STOP),
            "home": lambda: self.driver.update({}, HOME),
            "steering": lambda: self.driver.update({LEFT: 1.0}),
            "closing": lambda: (self.driver.end_own_moves(), self.driver.stop()),
        }.items():
            with self.subTest(name):
                self.setUp()
                self.run_for(1, command=HUNT)
                act()
                self.robot.stop_all.assert_called_once()
                self.assertEqual(self.driver.mode, "")
                self.assertEqual(self.robot.go_home.called, name == "home")
                self.roll_out()
                self.run_for(5)
                self.follower.start.assert_not_called()

    def test_losing_focus_does_not_end_a_hunt_departure(self):
        self.run_for(1, command=HUNT)
        self.driver.update({}, CANCEL)
        self.robot.stop_all.assert_not_called()
        self.assertEqual(self.driver.mode, HUNT)

    def test_only_forward_leaves_the_dock(self):
        for wanted, command in (({LEFT: 1.0}, ""), ({}, TURN_AROUND)):
            with self.subTest(command or "left"):
                self.setUp()
                self.run_for(0.2, wanted, command)
                self.robot.enter_remote.assert_not_called()
                self.assertIn("Drive forward", self.driver.message)

    def test_stays_while_station_works_battery_is_low_or_camera_is_off(self):
        for name, change in {"station": {"status": BUSY}, "battery": {"battery": 20}, "camera": {}}.items():
            with self.subTest(name):
                self.setUp()
                self.follower.ready = name != "camera"
                for key, value in change.items():
                    setattr(self, key, value)
                self.run_for(1, command=HUNT)
                self.robot.enter_remote.assert_not_called()
                self.assertEqual(self.driver.mode, "")
        self.setUp()
        self.status = BUSY
        self.run_for(0.2, GO)
        self.robot.enter_remote.assert_not_called()
        self.assertEqual(self.driver.message, drive.STATION_BUSY)

    def test_gives_up_when_it_stays_or_turns_back(self):
        for name, status in (("timeout", CHARGED), ("error", 15), ("going home", 6)):
            with self.subTest(name):
                self.setUp()
                self.run_for(1, command=HUNT)
                self.status = status
                self.run_for(11 if name == "timeout" else 1)
                self.robot.stop_all.assert_called_once()
                self.robot.enter_remote.assert_called_once()
                self.assertIn("didn't leave", self.driver.message)
                self.assertEqual(self.driver.mode, "")

    def test_refusal_moves_nothing(self):
        self.robot.enter_remote.side_effect = Refused("code -1")
        self.run_for(2, command=HUNT)
        self.robot.enter_remote.assert_called_once()
        self.robot.press.assert_not_called()
        self.assertIn("can't leave", self.driver.message)
        self.assertEqual(self.driver.mode, "")

    def test_lost_answer_is_not_repeated_and_stops_it(self):
        self.robot.enter_remote.side_effect = NoAnswer("nothing")
        self.run_for(1, command=HUNT)
        self.robot.enter_remote.assert_called_once()
        self.robot.stop_all.assert_called_once()
        self.assertEqual(self.driver.mode, "")

    def test_warns_when_the_stop_is_not_confirmed(self):
        self.run_for(1, command=HUNT)
        self.robot.stop_all.side_effect = lambda: False
        self.driver.update({}, STOP)
        self.assertTrue(self.driver.message.startswith("NO ANSWER"))

    def test_no_hunt_when_the_stop_outside_is_not_confirmed(self):
        self.run_for(1, command=HUNT)
        self.robot.stop_all.side_effect = lambda: False
        self.roll_out()
        self.run_for(4)
        self.follower.start.assert_not_called()
        self.assertEqual(self.driver.mode, "")
        self.assertTrue(self.driver.message.startswith("NO ANSWER"))

    def test_turns_around_for_half_a_circle_without_measuring(self):
        self.status, self.charging = IDLE, 2
        self.run_for(0.1, command=TURN_AROUND)  # into remote control, then the press
        self.assertEqual(self.robot.held, [drive.RIGHT])
        self.run_for(drive.CIRCLE / 2 - 0.3)
        self.robot.lift.assert_not_called()
        self.run_for(0.4)
        self.robot.lift.assert_called_once_with(drive.RIGHT)
        self.assertEqual(self.driver.message, "Driving.")

    def test_normal_start_is_unchanged(self):
        self.status, self.charging = IDLE, 2
        self.run_for(0.3, GO)
        self.assertEqual(self.driver.moving(), "forward")
        self.robot.enter_remote.assert_called_once()
        self.robot.press.assert_called_with(FORWARD)
