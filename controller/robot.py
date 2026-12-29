"""Talks to the vacuum over the local network with Xiaomi's miIO protocol.

Packet layout as in python-miio (miio/protocol.py). The remote control actions
are from the published spec of xiaomi.vacuum.ov21gl.
"""

import hashlib
import json
import re
import socket
import struct
import threading
import time
from ipaddress import IPv4Address
from typing import Any, NamedTuple

from Crypto.Cipher import AES
from Crypto.Util.Padding import pad, unpad

from controller import ROOT

SUPPORTED_MODEL = "xiaomi.vacuum.ov21gl"
CONFIG = ROOT / "config.json"
LOGS = ROOT / "logs"
PORT = 54321
HELLO = bytes.fromhex("21310020" + "ff" * 28)


class Button(NamedTuple):
    name: str
    press: int
    lift: int


FORWARD = Button("forward", 1, 2)
LEFT = Button("left", 3, 4)
RIGHT = Button("right", 5, 6)

STATUS = (2, 2)
BATTERY = (3, 1)
CHARGING = (3, 2)
SUCTION = 2, 9
CARPET_BOOST = 2, 20
VOLUME = 4, 2  # 0 to 100
SUCTION_SILENT = 1  # the lowest, there is no off

STATUS_IDLE = 1
STATUS_CHARGING = 2
STATUS_PAUSED = 5
STATUS_REMOTE = 8
STATUS_CHARGED = 9
STATUS_ERROR = 15
STATUS_WAY_HOME_BROKEN_OFF = 19
STATUSES_GOING_HOME = {6, 7}
STATUSES_STATION_BUSY = {12, 14}  # emptying, washing or drying
STATUSES_AT_DOCK = {STATUS_CHARGING, STATUS_CHARGED, *STATUSES_STATION_BUSY}


class RobotError(Exception):
    pass


class NoAnswer(RobotError):
    pass


class Refused(RobotError):
    pass


class Log:
    """One JSON line per event in logs/. Never gets the token."""

    def __init__(self, name: str) -> None:
        LOGS.mkdir(exist_ok=True)
        self.path = LOGS / time.strftime(f"{name}-%Y%m%d-%H%M%S.jsonl")
        self._start = time.monotonic()
        self._lock = threading.Lock()

    def add(self, event: str, **data: Any) -> None:
        line = {"t": round(time.monotonic() - self._start, 3), "event": event, **data}
        try:
            with self._lock, self.path.open("a", encoding="utf-8") as file:
                file.write(json.dumps(line, ensure_ascii=False) + "\n")
        except OSError:
            # A full disk must never prevent a lift or emergency stop.
            pass


class Robot:
    def __init__(self, ip: str, token: str, port: int = PORT):
        self._token = bytes.fromhex(token)
        self._key = hashlib.md5(self._token).digest()
        self._iv = hashlib.md5(self._key + self._token).digest()
        self._socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            self._socket.connect((ip, port))
            self.own_ip: str = self._socket.getsockname()[0]
            self._request_id = int(time.time()) % 100_000
            self.held: list[Button] = []
            self.device_id = b""
            if not any(self._hello(1.0) for _ in range(3)):
                raise NoAnswer("The robot doesn't answer. Is it on, and on the same network?")
        except Exception:
            self.close()
            raise

    @classmethod
    def from_config(cls) -> "Robot":
        if not CONFIG.exists():
            raise RobotError("Choose your region and connect your vacuum.")
        config = json.loads(CONFIG.read_bytes())
        if not isinstance(config, dict) or config.get("model") != SUPPORTED_MODEL:
            raise RobotError("Only Xiaomi Robot Vacuum 5 Pro (ov21gl) is supported.")
        if not re.fullmatch(r"[a-fA-F0-9]{32}", config["token"]) or not str(config["did"]).isdecimal():
            raise RobotError("Invalid local credentials. Refresh the connection.")
        if config.get("pass_token") and (
            not str(config.get("user_id", "")).isdecimal()
            or not re.fullmatch("[a-z0-9]{2}", config.get("server", ""))
            or not isinstance(config["pass_token"], str)
        ):
            raise RobotError("Incomplete camera credentials. Refresh the connection.")
        robot = cls(str(IPv4Address(config["ip"])), config["token"])
        try:
            if (
                int.from_bytes(robot.device_id, "big") != int(config["did"]) & 0xFFFFFFFF
                or robot.identity()[0] != SUPPORTED_MODEL
            ):
                raise RobotError("Device mismatch. Refresh the saved connection.")
        except Exception:
            robot.close()
            raise
        return robot

    def close(self) -> None:
        self._socket.close()

    def identity(self) -> tuple[str, str]:
        """Model and firmware. The spec's own properties for these come back empty.

        The same answer holds the token and Wi-Fi details, so nothing else leaves here.
        """
        info = self._call("miIO.info", [], timeout=2.0, tries=3)
        return info["model"], info["fw_ver"]

    def get(self, *properties: tuple[int, int], timeout: float = 1.0, tries: int = 3) -> list[Any]:
        asked = [{"did": f"{s}-{p}", "siid": s, "piid": p} for s, p in properties]
        answers = self._call("get_properties", asked, timeout, tries)
        if not isinstance(answers, list) or not all(
            isinstance(a, dict) and isinstance(a.get("siid"), int) and isinstance(a.get("piid"), int)
            for a in answers
        ):
            raise RobotError("Invalid property response.")
        values = {(a["siid"], a["piid"]): a.get("value") for a in answers if a.get("code") == 0}
        return [values.get(p) for p in properties]

    def set(self, wanted: tuple[int, int], value: int) -> None:
        siid, piid = wanted
        change = {"did": f"{siid}-{piid}", "siid": siid, "piid": piid, "value": value}
        answer = self._call("set_properties", [change], timeout=1.0, tries=2)
        if not isinstance(answer, list) or not answer or not isinstance(answer[0], dict):
            raise RobotError("Invalid setting response.")
        if answer[0].get("code") != 0:
            raise Refused(f"The robot refused {value} for {siid}/{piid}: code {answer[0].get('code')}")

    def enter_remote(self) -> None:
        self._action(28)

    def press(self, button: Button, timeout: float = 1.0) -> None:
        """Start moving. Never retried: a lost answer may still mean it moves."""
        if button not in self.held:
            self.held.append(button)
        self._action(26, button.press, timeout)

    def lift(self, button: Button, tries: int = 4) -> None:
        self._action(26, button.lift, timeout=0.5, tries=tries)
        if button in self.held:
            self.held.remove(button)

    def stop_all(self) -> bool:
        """Lift everything and leave remote mode. True once the robot confirms it."""
        for button in dict.fromkeys([*self.held, FORWARD, LEFT, RIGHT]):
            try:
                self.lift(button, tries=2)
            except (RobotError, OSError):
                pass
        try:
            self._action(29, timeout=0.5, tries=4)
        except (RobotError, OSError):
            pass
        try:
            for _ in range(10):
                if self.get(STATUS)[0] not in (STATUS_REMOTE, None):
                    self.held.clear()
                    return True
                time.sleep(0.3)
        except (RobotError, OSError):
            pass
        return False

    def play_preview(self) -> None:
        """Play the installed Xiaomi voice sample without arguments."""
        self._action(27)

    def go_home(self) -> None:
        self._action(3, tries=3)

    def stop_task(self) -> None:
        """End what it does by itself, such as going home."""
        self._action(2, tries=3)

    def _action(
        self, aiid: int, button_code: int | None = None, timeout: float = 1.0, tries: int = 1
    ) -> None:
        inputs = [] if button_code is None else [{"piid": 39, "value": button_code}]
        params = {"did": f"call-2-{aiid}", "siid": 2, "aiid": aiid, "in": inputs}
        answer = self._call("action", params, timeout, tries)
        if answer.get("code") != 0:
            raise Refused(f"The robot refused action 2/{aiid} {inputs}: code {answer.get('code')}")

    def _hello(self, timeout: float) -> bool:
        """Learn the robot's id and clock; it ignores packets with a stale time."""
        try:
            self._socket.send(HELLO)
            deadline = time.monotonic() + timeout
            while (left := deadline - time.monotonic()) > 0:
                self._socket.settimeout(left)
                data = self._socket.recv(65535)
                if len(data) == 32 and data[:4] == HELLO[:4]:
                    break
            else:
                return False
        except OSError:
            return False
        self.device_id = data[8:12]
        self._clock_offset = int.from_bytes(data[12:16], "big") - time.monotonic()
        return True

    def _call(self, method: str, params: Any, timeout: float, tries: int) -> Any:
        for attempt in range(tries):
            if attempt:
                self._hello(timeout)
            self._request_id += 1
            try:
                self._socket.send(self._pack({"id": self._request_id, "method": method, "params": params}))
                answer = self._receive(self._request_id, timeout)
            except OSError:
                continue
            except ValueError:
                raise RobotError(f"Unreadable answer to {method}.") from None
            if "error" in answer or "result" not in answer:
                raise RobotError(f"Robot rejected {method}. Check pairing and credentials.")
            if method in ("action", "miIO.info") and not isinstance(answer["result"], dict):
                raise RobotError(f"Invalid response to {method}.")
            return answer["result"]
        raise NoAnswer(f"No answer to {method}")

    def _pack(self, request: dict[str, Any]) -> bytes:
        body = pad(json.dumps(request).encode() + b"\0", 16)
        body = AES.new(self._key, AES.MODE_CBC, self._iv).encrypt(body)
        stamp = int(time.monotonic() + self._clock_offset) + 1
        header = struct.pack(">HHI4sI", 0x2131, 32 + len(body), 0, self.device_id, stamp)
        return header + hashlib.md5(header + self._token + body).digest() + body

    def _receive(self, request_id: int, timeout: float) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        while (left := deadline - time.monotonic()) > 0:
            self._socket.settimeout(left)
            data = self._socket.recv(65535)
            header, checksum, body = data[:16], data[16:32], data[32:]
            if not body or hashlib.md5(header + self._token + body).digest() != checksum:
                continue
            plain = unpad(AES.new(self._key, AES.MODE_CBC, self._iv).decrypt(body), 16)
            answer = json.loads(plain.rstrip(b"\0"))
            if isinstance(answer, dict) and answer.get("id") == request_id:
                return answer
        raise TimeoutError
