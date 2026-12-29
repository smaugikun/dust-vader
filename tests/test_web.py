"""Use loopback and simulated inputs only. Never load a saved browser key."""

import http.client
import json
import unittest
from unittest.mock import Mock, patch

from controller import web
from controller.controls import CANCEL, HOME, HUNT, STOP, TURN_AROUND
from controller.robot import FORWARD


class PhoneTests(unittest.TestCase):
    def setUp(self):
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

    def test_browser_audio_controls_do_not_override_stop(self):
        for index, option in enumerate(web.VOICE_COMMANDS, 2):
            self.page.hear("a", 0, 0, option, index)
            self.assertEqual(self.page.input(), (option, {}))
        self.page.hear("a", 0, 0, "test", 20)
        self.page.hear("a", 0, 0, STOP, 21)
        self.page.hear("a", 0, 0, "louder", 22)
        self.assertEqual(self.page.input(), (STOP, {}))

    def test_pairing_code_and_retry_limit(self):
        self.assertTrue(len(self.page.code) == 8 and any(c.isdigit() for c in self.page.code)
                        and any(c.isalpha() for c in self.page.code))
        self.assertNotIn(self.page.code, self.page.address)
        with patch.object(web.time, "monotonic", return_value=0):
            for _ in range(web.PAIR_ATTEMPTS):
                self.assertEqual(self.page.pair("client", ""), 403)
            self.assertEqual(self.page.pair("client", self.page.code), 429)
        with patch.object(web.time, "monotonic", return_value=61):
            self.assertEqual(self.page.pair("client", self.page.code.upper()), 200)

    def test_browser_must_pair_and_invalid_sticks_are_refused(self):
        client = http.client.HTTPConnection("127.0.0.1", self.page._server.server_port, timeout=2)
        self.addCleanup(client.close)
        client.request("GET", "/")
        self.assertIn(b"Pair this browser", client.getresponse().read())
        client.request("GET", "/picture")
        self.assertEqual(client.getresponse().status, 403)
        client.request("POST", "/state", "{}")
        self.assertEqual(client.getresponse().status, 403)
        client.request("POST", "/pair", json.dumps({"code": self.page.code}))
        response = client.getresponse()
        self.assertEqual(response.status, 204)
        cookie = response.getheader("Set-Cookie")
        self.assertTrue("HttpOnly" in cookie and "SameSite=Strict" in cookie)
        response.read()
        headers = {"Cookie": cookie.split(";")[0]}
        client.request("GET", "/", headers=headers)
        self.assertIn(b"Return to station", client.getresponse().read())
        client.request("POST", "/state", "{}", {**headers, "Origin": "http://example.invalid"})
        self.assertEqual(client.getresponse().status, 403)
        for value in (2, -2, float("nan"), float("inf"), True, "1"):
            body = json.dumps(dict(page="a", drive=value, turn=0, sequence=2))
            client.request("POST", "/state", body, headers)
            self.assertEqual(client.getresponse().status, 400)
        self.assertEqual(self.page.input(), ("", {}))
        client.request("POST", "/state", json.dumps({"command": STOP}), headers)
        self.assertEqual(client.getresponse().status, 200)
        self.assertEqual(self.page.input(), (STOP, {}))

    def test_phone_overlay_stays_with_its_frame(self):
        frame, stamp = object(), web.time.monotonic()
        self.page._camera = Mock()
        self.page._camera.snapshot.return_value = frame, stamp
        driver = Mock(battery=80, volume=60, message="Ready", mode="")
        driver.sees.return_value = "first", []
        self.page.show(driver, True)
        self.page._camera.snapshot.return_value = object(), stamp + 1
        with patch.object(web, "jpeg", return_value=b"synthetic") as encode:
            taken, _, seen = self.page.next_picture("")
        encode.assert_called_once_with(frame)
        self.assertEqual(taken, str(stamp))
        self.assertEqual(json.loads(seen)["saw"], "first")
