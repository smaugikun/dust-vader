"""Use loopback and simulated inputs only. Never load a saved browser key."""

import http.client
import json
import unittest
from unittest.mock import Mock, patch

import web
from controls import CANCEL, HOME, HUNT, STOP, TURN_AROUND
from robot import FORWARD


class PhoneTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(web, "_key", return_value="x" * web.KEY_LENGTH))
        self.page = web.WebPage("127.0.0.1", None, Mock(), port=0)
        self.addCleanup(self.page.close)
        self.page.hear("a", 0, 0, "", 1)

    def test_stop_wins_and_requires_neutral_afterward(self):
        self.page.hear("a", -1, 0, "", 2)
        self.assertIn(FORWARD, self.page.input()[1])
        self.page.hear("b", 0, 0, STOP, 1)
        self.page.hear("a", 1, 0, HOME, 3)
        self.assertEqual(self.page.input(), (STOP, {}))
        self.page.hear("a", -1, 0, HUNT, 4)
        self.assertEqual(self.page.input(), ("", {}))
        self.page.hear("a", 0, 0, "", 5)
        self.page.hear("a", -1, 0, "", 6)
        self.assertIn(FORWARD, self.page.input()[1])

    def test_out_of_order_input_and_expired_commands(self):
        self.page.hear("a", 0, 0, "", 4)
        self.page.hear("a", -1, 0, HUNT, 3)
        self.assertEqual(self.page.input(), ("", {}))
        self.page.hear("a", 0, 0, HUNT, 5)
        self.page._visitors["a"].seen -= 1
        self.assertEqual(self.page.input(), ("", {}))
        self.page.hear("a", -1, 0, "", 6)
        self.assertEqual(self.page.input(), ("", {}))

    def test_turn_loses_heartbeat(self):
        self.page.hear("a", 1, 0, "", 2)
        self.assertEqual(self.page.input(), (TURN_AROUND, {}))
        self.page._visitors["a"].seen -= 1
        self.assertEqual(self.page.input(), (CANCEL, {}))

    def test_refuse_wrong_path_and_invalid_sticks(self):
        client = http.client.HTTPConnection("127.0.0.1", self.page._server.server_port, timeout=2)
        self.addCleanup(client.close)
        client.request("GET", "/")
        self.assertEqual(client.getresponse().status, 404)
        for value in (2, -2, float("nan"), float("inf"), True, "1"):
            body = json.dumps(dict(page="a", drive=value, turn=0, sequence=2))
            client.request("POST", f"/{self.page.key}/state", body)
            self.assertEqual(client.getresponse().status, 400)
        self.assertEqual(self.page.input(), ("", {}))
        client.request("POST", f"/{self.page.key}/state", json.dumps({"command": STOP}))
        self.assertEqual(client.getresponse().status, 200)
        self.assertEqual(self.page.input(), (STOP, {}))

    def test_phone_overlay_stays_with_its_frame(self):
        frame, stamp = object(), web.time.monotonic()
        self.page._camera = Mock()
        self.page._camera.snapshot.return_value = frame, stamp
        driver = Mock(battery=80, volume=60, message="Ready", mode="", hunt_style="Patrol")
        driver.sees.return_value = "first", []
        self.page.show(driver, True)
        self.page._camera.snapshot.return_value = object(), stamp + 1
        with patch.object(web, "jpeg", return_value=b"synthetic") as encode:
            taken, _, seen = self.page.next_picture("")
        encode.assert_called_once_with(frame)
        self.assertEqual(taken, str(stamp))
        self.assertEqual(json.loads(seen)["saw"], "first")
