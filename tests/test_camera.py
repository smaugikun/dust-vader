"""Offline test for delivery of the latest camera frame."""

import threading
import unittest
from unittest.mock import Mock

from controller.camera import Camera


class CameraTests(unittest.TestCase):
    def test_consumers_share_latest_frame_and_skip_backlog(self):
        camera = Camera.__new__(Camera)
        camera._closing = threading.Event()
        camera._published = threading.Condition()
        camera.frame, camera.frame_time = "a", 1.0
        stop = threading.Event()
        people = camera.frames(stop, Mock(), "people")
        depth = camera.frames(stop, Mock(), "depth")
        self.assertEqual(next(people), ("a", 1.0))
        camera.frame, camera.frame_time = "b", 2.0
        self.assertEqual(next(depth), ("b", 2.0))
        camera.frame, camera.frame_time = "c", 3.0
        self.assertEqual(next(people), ("c", 3.0))
        stop.set()
        self.assertIsNone(next(depth, None))
        self.assertIsNone(next(people, None))
