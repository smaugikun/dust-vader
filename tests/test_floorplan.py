import base64
import json
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest.mock import Mock, patch

from hunt import refresh_floor
from hunt.brain import Place, Way
from hunt.exploration import Search
from hunt.floorplan import FloorPlan
from hunt.refresh_floor import build

NAMES = {4: "Kitchen", 5: "Hall", 6: "Study"}
INVENTORY = (789, NAMES)
EAST = Way(0, 2, "Hall", "front", False, (0, 2))
WEST = Way(180, 3, "Study", "back", False, (0, -3))
HERE = Place(0, 0, 0)


def fixture():
    grid = bytes([4] * 10 + [5] * 10 + [6] * 10) * 10
    return dict(
        map_id=2,
        origin_x=0,
        origin_y=0,
        width=30,
        height=10,
        resolution=100,
        map_data=base64.b64encode(zlib.compress(grid)).decode(),
        fb_regions=[],
        fb_walls=[],
        room_attrs=[
            dict(id=k, room_name=v, name_pos_x=500 + 1000 * i, name_pos_y=500)
            for i, (k, v) in enumerate(NAMES.items())
        ],
        map_3d_info={
            "rooms": [
                dict(room_id=k, lines=[dict(type=1, segment=[x, 100, x, 900]) for x in xs])
                for k, xs in [(4, [1000]), (5, [1050, 2000]), (6, [2000])]
            ]
        },
    )


class FloorTests(unittest.TestCase):
    def setUp(self):
        self.plan, self.data = build(fixture(), INVENTORY, 2)

    def spin(self, yaws=(1571, 785, 0)):
        for t, yaw in enumerate(yaws):
            self.plan.observe(t, 2, json.dumps({"position": dict(x=500, y=500, yaw=yaw)}), 45 * t - 90)
        return self.plan.locate(0, 2.1)

    def test_grid_and_reciprocal_doors(self):
        self.assertEqual(self.plan.room_at(500, 500), 4)
        self.assertIsNone(self.plan.room_at(-500, 500))
        self.assertEqual(self.plan.doors[4, 5], (1025, 500))
        self.assertEqual(set(self.plan.doors), {(4, 5), (5, 4), (5, 6), (6, 5)})

    def test_route_through_visited_room_only_with_matching_view(self):
        pose = self.spin()
        self.assertEqual(self.plan.guide(pose, {4, 5}, [WEST, EAST]), (5, EAST))
        self.assertIsNone(self.plan.guide(pose, {4, 5}, [WEST]))
        self.assertIsNone(self.plan.guide(pose, {4, 5, 6}, [EAST]))

    def test_equal_routes_favor_more_unsearched_rooms_in_either_map_order(self):
        pose = (5, (1500, 500), 0)
        self.plan.doors.update({(4, 7): (250, 500), (6, 8): (2600, 500), (6, 9): (2800, 500)})
        for _ in range(2):
            self.assertEqual(self.plan.guide(pose, {4, 5, 6}, [WEST, EAST]), (6, EAST))
            self.plan.doors = dict(reversed(self.plan.doors.items()))
        # A closer unexplored room wins. Invisible exits cannot win.
        self.assertEqual(self.plan.guide(pose, {5, 6}, [WEST, EAST]), (4, WEST))
        self.assertEqual(self.plan.guide(pose, {4, 5, 6}, [WEST]), (4, WEST))

    def test_frontiers_ignore_cycles_exclusions_and_unknown_interiors(self):
        self.plan.doors.update({(6, 7): (2600, 500), (7, 8): (2800, 500), (6, 4): (1200, 500)})
        self.assertEqual(self.plan.frontiers(5, 6, {4, 5, 6}), [2])
        self.plan.excluded = [(2550, 400, 2650, 600)]
        self.assertEqual(self.plan.frontiers(5, 6, {4, 5, 6}), [])

    def test_equal_routes_prefer_unseen_camera_view(self):
        pose = (5, (1500, 500), 0)
        self.assertEqual(self.plan.guide(pose, {5}, [WEST._replace(known=True), EAST]), (6, EAST))

    def test_stale_wrong_direction_or_missing_pose(self):
        self.assertIsNone(self.spin((0, 0, 0)))
        self.assertIsNone(self.spin((-1571, -785, 0)))
        self.plan.reset()
        self.assertIsNotNone(self.spin())
        self.assertIsNone(self.plan.locate(0, 6))
        self.plan.observe(3, 2, None, 0)
        self.assertFalse(self.plan.active)

    def test_mismatched_map_or_grid(self):
        self.spin()
        self.plan.observe(3, 1, "{}", 0)
        self.assertFalse(self.plan.active)
        with self.assertRaises(ValueError):
            FloorPlan(self.data, (2, NAMES))
        m = fixture()
        m["room_attrs"][0]["name_pos_x"] = 2000
        with self.assertRaises(ValueError):
            build(m, INVENTORY, 2)

    def test_frozen_tail_invalidates_earlier_good_turns(self):
        self.assertIsNotNone(self.spin())
        self.plan.observe(3, 2, json.dumps({"position": dict(x=500, y=500, yaw=0)}), 45)
        self.assertIsNone(self.plan.locate(0, 3.1))

    def test_wall_and_exclusion(self):
        self.plan.excluded = [(900, 0, 1100, 1000)]
        pose = self.spin()
        self.assertIsNone(self.plan.guide(pose, {4}, [EAST]))
        self.assertFalse(self.plan.allowed(pose, EAST, HERE))
        self.assertTrue(self.plan.allowed(pose, WEST, HERE))

    def test_side_opening_bearing_and_distance_respect_walls(self):
        pose = (4, (500, 500), 90)
        self.assertEqual(list(self.plan.nearby_doors(pose)), [(5, 90, 0.525)])
        self.plan.excluded = [(750, 0, 900, 1000)]
        self.assertEqual(list(self.plan.nearby_doors(pose)), [])

    def test_map_preference_respects_failed_door(self):
        search = Search(INVENTORY)
        self.assertEqual(search.plan([WEST, EAST], HERE, 0.6, EAST), EAST)
        search.finish(False, False)
        self.assertEqual(search.plan([WEST, EAST], HERE, 0.6, EAST), WEST)

    def test_position_after_chase_does_not_invent_connection(self):
        search = Search(INVENTORY)
        for key in [4, 5, 4]:
            search.scan(NAMES[key], confirmed=key)
        self.assertEqual(search.room, 0)
        self.assertEqual(search.remaining, ["Study"])
        self.assertFalse(search.links)

    def test_hunt_polls_position_with_status(self):
        from tests.controller_fixture import HUNT, STATUS_IDLE, Driver

        robot = Mock(held=[])
        robot.get.return_value = (STATUS_IDLE, 80, 0, 50, 2, '{"position":{"x":500,"y":500,"yaw":0}}')
        follower = Mock()
        follower.brain.floor = self.plan
        follower.brain.heading_degrees = 42
        with patch("controller.settings.load", return_value={}):
            driver = Driver(robot, Mock(), follower)
        driver.mode = HUNT
        driver._look()
        self.assertEqual(robot.get.call_args.args[-2:], ((10, 6), (10, 4)))
        self.assertEqual(self.plan.samples[-1][1], 4)
        self.assertEqual(self.plan.samples[-1][-1], 42)


class RefreshTests(unittest.TestCase):
    def test_only_verified_map_becomes_available(self):
        for current in (2, 3):
            brain = Mock(inventory=INVENTORY, map_ready=False)
            robot = Mock()
            robot.get.side_effect = [('{"obj_name":"sample"}', 2), (current,)]
            with (
                tempfile.TemporaryDirectory() as folder,
                patch.object(refresh_floor, "LOGS", Path(folder)),
                patch.object(refresh_floor.Robot, "from_config", return_value=robot),
                patch.object(refresh_floor, "room_inventory", return_value=INVENTORY),
                patch.object(refresh_floor, "download", return_value=fixture()),
            ):
                refresh_floor.refresh(brain, Mock())
                self.assertEqual(brain.map_ready, current == 2)
                self.assertEqual((Path(folder) / "xiaomi-floor.json").exists(), current == 2)
                robot.close.assert_called_once()
