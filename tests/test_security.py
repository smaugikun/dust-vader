import json
import queue
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import security_panel as ui
from setup import get_token
from tests.controller_fixture import drive


class RefreshTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "config.json"
        # Each module holds its own CONFIG. Patch both, or a test could reach the real file.
        for module in (ui, get_token):
            patcher = patch.object(module, "CONFIG", self.path)
            patcher.start()
            self.addCleanup(patcher.stop)

        self.old = dict(
            name="Test",
            did="123",
            model=ui.SUPPORTED_MODEL,
            server="de",
            user_id="1",
            token="a" * 32,
            pass_token="old",
            ip="192.0.2.1",
        )
        self.path.write_text(json.dumps(self.old))
        self.device = dict(did=123, model=self.old["model"], localip="192.0.2.2", token="b" * 32)
        self.cloud = Mock(user_id="1", pass_token="new")
        self.cloud.vacuums.return_value = [dict(self.device, did=456), self.device]
        self.cloud.camera_connection.return_value = "cs2"
        self.robot = Mock(device_id=(123).to_bytes(4, "big"))
        self.robot.identity.return_value = (self.old["model"], "test")

    def saved(self):
        return json.loads(self.path.read_text())

    def refresh(self):
        events = queue.Queue()
        with (
            patch.object(ui, "Cloud", return_value=self.cloud),
            patch.object(ui, "Robot", return_value=self.robot),
        ):
            ui.refresh(events)
        return list(events.queue)

    def show(self, event):
        """Let a panel without a window handle one event and return the text it ends on."""
        panel = ui.Panel.__new__(ui.Panel)
        panel.events = queue.Queue()
        panel.root, panel.picture, panel.status = Mock(), Mock(), Mock()
        panel.buttons = [Mock()]
        panel.region, panel.regions = Mock(), Mock()
        panel.events.put(event)
        panel.poll()
        panel.buttons[0].configure.assert_called_with(state="normal")
        return panel.status.configure.call_args.kwargs["text"]

    def test_selects_saved_device_and_closes_connection(self):
        with patch.object(ui, "Robot", return_value=self.robot) as connect:
            updated = ui.prepare(self.cloud, self.old)
        connect.assert_called_once_with("192.0.2.2", "b" * 32)
        self.robot.close.assert_called_once()
        self.assertEqual(updated, self.old | {"ip": "192.0.2.2", "token": "b" * 32, "pass_token": "new"})
        self.assertEqual(self.old["pass_token"], "old")

    def test_rejects_other_account_device_or_model(self):
        with patch.object(ui, "Robot") as connect:
            for field, value in (("user_id", "9"), ("did", "789"), ("model", "different"), ("server", None)):
                with self.subTest(field), self.assertRaises(ui.SetupError):
                    ui.prepare(self.cloud, self.old | {field: value})
            connect.assert_not_called()

    def test_rejects_bad_token_or_missing_camera(self):
        with patch.object(ui, "Robot") as connect:
            with patch.dict(self.device, token="invalid"), self.assertRaises(ui.SetupError):
                ui.prepare(self.cloud, self.old)
            self.cloud.camera_connection.return_value = "none"
            with self.assertRaises(ui.SetupError):
                ui.prepare(self.cloud, self.old)
            connect.assert_not_called()

    def test_rejects_another_device_at_the_address(self):
        self.robot.device_id = bytes(4)
        with patch.object(ui, "Robot", return_value=self.robot), self.assertRaises(ui.SetupError):
            ui.prepare(self.cloud, self.old)
        self.robot.close.assert_called_once()

    def test_first_connection(self):
        self.path.unlink()
        self.cloud.vacuums.return_value = [self.device]
        self.show(self.refresh()[-1])
        self.assertEqual(self.saved()["did"], "123")
        self.cloud.vacuums.assert_called_once_with("de")

    def test_bad_session_cannot_replace_saved_connection(self):
        for invalid in (["bad"], " ", None):
            self.cloud.pass_token = invalid
            self.assertEqual(self.refresh()[-1][0], "error")
            self.assertEqual(self.saved(), self.old)

    def test_multiple_candidates_are_not_auto_selected(self):
        self.path.unlink()
        self.assertEqual(self.refresh()[-1][0], "error")
        self.assertFalse(self.path.exists())

    def test_successful_refresh_is_saved(self):
        *_, event = self.refresh()
        self.assertEqual(event[0], "ready")
        self.assertEqual(self.saved(), self.old)
        self.assertIn("New local token", self.show(event))
        self.assertEqual(self.saved(), self.old | {"ip": "192.0.2.2", "token": "b" * 32, "pass_token": "new"})

    def test_reports_unchanged_token(self):
        self.device["token"] = self.old["token"]
        *_, event = self.refresh()
        self.assertIn("token is unchanged", self.show(event))
        self.assertEqual(self.saved()["pass_token"], "new")

    def test_config_changed_during_sign_in_is_kept(self):
        *_, event = self.refresh()
        edited = self.old | {"name": "Edited"}
        self.path.write_text(json.dumps(edited))
        self.assertIn("changed during sign-in", self.show(event))
        self.assertEqual(self.saved(), edited)

    def test_failed_login_keeps_file_and_hides_details(self):
        for error in (ValueError("private response"), SystemExit("private response")):
            with self.subTest(type(error).__name__):
                self.cloud.login.side_effect = error
                [(kind, text)] = self.refresh()
                self.assertEqual(kind, "error")
                self.assertNotIn("private", text)
                self.assertEqual(self.saved(), self.old)

    def test_failed_save_keeps_file_and_leaves_no_copy(self):
        with patch.object(Path, "replace", side_effect=PermissionError), self.assertRaises(PermissionError):
            get_token.save_config(self.old | {"token": "b" * 32})
        self.assertEqual(self.saved(), self.old)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])


class StartupTests(unittest.TestCase):
    def test_failed_start_opens_panel_with_the_reason(self):
        for error, reason in (
            (drive.NoAnswer("The robot doesn't answer."), "The robot doesn't answer."),
            (OSError("unreachable"), "network"),
            (json.JSONDecodeError("bad", "secret", 0), "config.json"),
        ):
            with (
                self.subTest(type(error).__name__),
                patch.object(drive, "Camera") as camera,
                patch.object(drive.Robot, "from_config", side_effect=error),
                patch.object(drive.subprocess, "Popen") as launch,
            ):
                drive.main()
                camera.assert_not_called()
                camera.is_set_up.assert_not_called()
                _, script, text = launch.call_args.args[0]
                self.assertEqual(Path(script).name, "security_panel.py")
                self.assertIn(reason, text)
                self.assertNotIn("secret", text)


class SecurityButtonTests(unittest.TestCase):
    def close_with_security(self, robot):
        """Run the controller until its Security button closes it. Return the panel and warning mocks."""
        robot.get.return_value = [50]  # the volume
        window = Mock(security_requested=True)
        window.closed.return_value = True
        with (
            patch.object(drive.Robot, "from_config", return_value=robot),
            patch.object(drive.Camera, "is_set_up", return_value=False),
            patch.object(drive.settings, "load", return_value={}),
            patch.object(drive, "Window", return_value=window),
            patch.object(drive, "steam_is_open", return_value=False),
            patch.multiple(drive, WebPage=Mock(return_value=Mock(input=Mock(return_value=("", {})))), Log=Mock()),
            patch.object(drive, "show_error") as warning,
            patch.object(drive, "open_security") as panel,
        ):
            drive.main()
        robot.set.assert_called_once_with(drive.VOLUME, 100)
        return panel, warning

    def test_opens_panel_after_closing(self):
        panel, warning = self.close_with_security(Mock(held=[]))
        panel.assert_called_once_with()
        warning.assert_not_called()

    def test_unconfirmed_stop_warns_and_keeps_panel_closed(self):
        robot = Mock(held=[drive.FORWARD])
        robot.stop_all.return_value = False
        panel, warning = self.close_with_security(robot)
        robot.stop_all.assert_called_once()
        self.assertIn("NO ANSWER", warning.call_args.args[0])
        panel.assert_not_called()
