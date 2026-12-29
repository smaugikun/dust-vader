import json
import unittest
from unittest.mock import Mock

from controller.robot import RobotError
from hunt.brain import Place, Way
from hunt.exploration import Search, room_inventory

HERE = Place(0, 0, 0)
FLOOR = Way(90, 3, "", "", False)
HALL = Way(0, 2, "Hall", "", True, (0, 2.6))
BACK = Way(180, 2, "return", "", True, (0, 1.4))
KITCHEN = Way(90, 2, "Kitchen", "", False, (2.6, 0))
ROOMS = {1: "Hall", 2: "Bedroom", 3: "Kitchen"}


class Rooms(unittest.TestCase):
    def setUp(self):
        self.map = Search((1, ROOMS))

    def select(self, *ways):
        return self.map.plan(ways, HERE, 0.6)

    def test_prediction_requires_a_visible_unblocked_exit(self):
        self.assertIs(self.map.plan([HALL, KITCHEN], HERE, 0.6, HALL, 85), KITCHEN)
        self.map.finish(False, False)
        self.assertIs(self.map.plan([HALL, KITCHEN], HERE, 0.6, HALL, 85), HALL)
        self.assertIsNone(self.map.plan([], HERE, 0.6, None, 85))

    def test_repeated_viewpoint_changes_direction_without_map(self):
        search = Search()
        straight = FLOOR._replace(heading=0, metres=3)
        for _ in range(2):
            self.assertIs(search.plan([straight, FLOOR], HERE, 0.6), straight)
            search.finish(True, False)
        self.assertIs(search.plan([straight, FLOOR], HERE, 0.6), FLOOR)
        self.assertIs(search.plan([straight, FLOOR], Place(2, 0, 0), 0.6), straight)
        self.assertIsNone(search.plan([], HERE, 0.6))

    def test_repeated_route_yields_to_unsearched_exit(self):
        self.map.scan("Bedroom")
        self.select(HALL)
        self.map.finish(True, False)
        self.map.scan("Hall")
        self.select(BACK)
        self.map.finish(True, False)
        self.map.scan("Bedroom")
        self.map.scan("Bedroom")
        self.assertIs(self.map.plan([HALL, KITCHEN], HERE, 0.6, HALL), KITCHEN)
        self.assertEqual(self.map.reason, "leave repeated route")
        self.assertEqual(set(self.map.last_scan), {0, 1})

    def test_three_room_cycle_yields_to_new_exit(self):
        self.map.recent.extend([0, 1, 2, 0, 1, 2])
        self.select(HALL, KITCHEN)
        self.map.exits[0][0].other = 1
        self.assertIs(self.map.plan([HALL, KITCHEN], HERE, 0.6, HALL), KITCHEN)
        self.assertEqual(self.map.reason, "leave repeated route")

    def test_inventory(self):
        payload = {"map_uid": 1, "rooms": [{"id": i, "name": name} for i, name in ROOMS.items()]}
        robot = Mock()
        robot.get.return_value = [json.dumps(payload)]
        self.assertEqual(room_inventory(robot), (1, ROOMS))
        robot.get.side_effect = RobotError()
        self.assertEqual(room_inventory(robot), (None, {}))

    def test_known_hall_instead_of_new_floor(self):
        self.assertEqual(self.select(FLOOR, HALL), HALL)

    def test_return_to_unfinished_branch(self):
        self.map.scan("Hall")
        bedroom = HALL._replace(behind="Bedroom", known=False)
        self.assertEqual(self.select(bedroom, KITCHEN), bedroom)
        self.map.finish(True, False)
        self.map.scan("Bedroom")
        self.assertEqual(self.select(FLOOR, BACK), BACK)
        self.map.finish(True, False)
        self.assertEqual(self.map.room, 0)
        self.assertEqual(self.select(bedroom, KITCHEN), KITCHEN)
        self.map.finish(True, False)
        self.assertFalse(self.map.done)
        self.map.scan("Kitchen")
        self.assertIn("estimated", self.map.done)
        self.assertEqual(len(self.map.exits), 3)
        self.assertEqual(self.map.remaining, [])

    def test_six_room_sweep(self):
        self.map = Search((11, {i: f"Room {i}" for i in range(6)}))
        self.map.scan("Room 0")
        branches = [HALL._replace(behind=f"Room {i}", goal=(i * 2, 2.6), known=False) for i in range(1, 6)]
        for i in range(1, 6):
            self.assertEqual(self.select(*branches), branches[i - 1])
            self.map.finish(True, False)
            self.map.scan(f"Room {i}")
            if i < 5:
                self.assertFalse(self.map.done)
                self.select(BACK._replace(goal=(i * 2, 1.4)))
                self.map.finish(True, False)
                self.assertEqual(self.map.room, 0)
        self.assertEqual(self.map.remaining, [])
        self.assertTrue(self.map.done)

    def test_interruption_and_failure(self):
        self.select(HALL)
        self.map.finish(False, True)
        self.assertEqual(self.map.exits[0][0].failures, 0)
        for _ in range(2):
            self.select(HALL)
            self.map.finish(False, False)
        self.assertEqual(self.select(HALL, FLOOR), FLOOR)
        self.assertEqual(self.map.room, 0)

    def test_next_pass_favors_unscanned_room_even_with_more_crossings(self):
        self.map.scan("Bedroom")
        for door, back in [(HALL, BACK), (KITCHEN, BACK._replace(goal=(2, -0.6)))]:
            self.select(door)
            self.map.finish(True, False)
            self.map.scan(door.behind)
            self.select(back)
            self.map.finish(True, False)
        self.assertEqual(self.map.room, 0)
        self.map.scanned = {0, 1}
        self.map.exits[0][1].crossings = 5
        self.assertEqual(self.select(HALL, KITCHEN), KITCHEN)
        self.assertEqual(self.select(HALL, FLOOR), FLOOR)
        self.assertEqual(self.map.reason, "look for remembered doorway")
        self.assertEqual(self.select(HALL, FLOOR._replace(heading=-90)), HALL)

    def test_no_new_room_from_changing_labels(self):
        for label in ROOMS.values():
            self.map.scan(label)
        self.assertEqual(len(self.map.remaining), 2)
        for _ in range(10):
            self.map.scan("other")
        self.assertIn("incomplete", self.map.done)

    def test_duplicate_names_never_claim_complete(self):
        self.map = Search((1, {1: "Bedroom", 2: "Bedroom"}))
        self.map.scan("Bedroom")
        self.assertEqual(self.map.labels, {})
        self.assertFalse(self.map.done)

    def test_reload_topology_without_stale_pose(self):
        self.map.scan("Hall")
        self.select(KITCHEN)
        self.map.finish(True, False)
        self.map.scan("Kitchen")
        directory = Mock()
        file = Mock()
        directory.__truediv__ = Mock(return_value=file)
        self.map.file = file
        self.map.save(Mock(), (2, 0))
        file.read_text.return_value = file.with_suffix.return_value.write_text.call_args.args[0]
        new = Search((1, ROOMS), directory)
        self.assertIn((1, 3), new.links)
        self.assertEqual(new.labels, {})
        self.assertEqual(new.exits, {0: []})
