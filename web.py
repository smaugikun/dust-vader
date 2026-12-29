"""The page for driving from a phone or another computer on the home network.

It never talks to the robot: it only collects what the pages ask for, and the
driving loop picks that up. Every address starts with a key, because the page
shows the inside of a home.
"""

import hmac
import json
import secrets
import socketserver
import sys
import threading
import time
from dataclasses import dataclass, field
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import TYPE_CHECKING, Any

from camera import Camera, jpeg
from controls import (
    CANCEL,
    HOME,
    HUNT,
    STOP,
    TURN_AROUND,
    PullBack,
    sticks_to_buttons,
    together,
)
from robot import Button, Log

if TYPE_CHECKING:
    from drive import Driver

PORT = 8130
PAGE = Path(__file__).with_name("page.html")
KEY_FILE = Path(__file__).with_name("page_key.txt")
KEY_LENGTH = 24
KEY_LETTERS = "abcdefghjkmnpqrstuvwxyz23456789"  # none that look alike

SILENT = 0.7  # seconds without news from a page before its sticks count as let go


@dataclass
class Visitor:
    """One open page."""

    seen: float = 0.0
    drive: float = 0.0
    turn: float = 0.0
    armed: bool = False
    sequence: int = -1
    pull: PullBack = field(default_factory=PullBack)


class WebPage:
    def __init__(self, ip: str, camera: Camera | None, log: Log, port: int = PORT) -> None:
        self.key = _key()
        self.address = ""
        self._camera = camera
        self._log = log
        self._lock = threading.Lock()
        self._visitors: dict[str, Visitor] = {}
        self._command = ""
        self._turned_by = self._requested_by = ""
        self._shown: dict[str, Any] = {"message": "Starting."}
        self._encoding = threading.Lock()
        self._encoded = "", b""
        self._picture = None, 0.0, "{}"
        self._server: _Server | None = None
        try:
            self._server = _Server((ip, port), partial(_Handler, self))
        except OSError as error:
            log.add("no page", why=str(error))
            return
        self._server.log = log
        self.address = f"http://{ip}:{self._server.server_port}/{self.key}/"
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def close(self) -> None:
        if self._server:
            self._server.shutdown()
            self._server.server_close()

    # For the driving loop

    def in_use(self) -> bool:
        with self._lock:
            return bool(self._visitors)

    def input(self) -> tuple[str, dict[Button, float]]:
        """Consume the command and sticks from the same heartbeat."""
        with self._lock:
            self._forget_silent()
            command, self._command = self._command, ""
            self._requested_by = ""
            return command, together(*(sticks_to_buttons((0.0, v.drive), v.turn) for v in self._visitors.values()))

    def show(self, driver: "Driver", can_hunt: bool) -> None:
        self._shown = {
            "battery": driver.battery,
            "volume": driver.volume,
            "moving": driver.moving(),
            "message": driver.message,
            "mode": driver.mode,
            "huntStyle": driver.hunt_style,
            "canHunt": can_hunt,
            "camera": self._camera is not None,
        }
        if self._camera and self.in_use():
            frame, taken = self._camera.snapshot()
            if taken != self._picture[1]:
                saw, marks = driver.sees(taken)
                seen = json.dumps({"saw": saw, "marks": [mark._asdict() for mark in marks]})
                self._picture = frame, taken, seen
        else:
            self._picture = None, 0.0, "{}"

    def _forget_silent(self) -> None:
        now = time.monotonic()
        for name in [n for n, v in self._visitors.items() if now - v.seen > SILENT]:
            gone = self._visitors.pop(name)
            self._log.add("page gone", drive=gone.drive, turn=gone.turn)
            if name == self._requested_by and self._command != STOP:
                self._command = self._requested_by = ""
            if name == self._turned_by:
                self._turned_by = ""
                if self._command in ("", TURN_AROUND):
                    self._command = CANCEL

    # For the pages

    def hear(self, name: str, drive: float, turn: float, command: str, sequence: int) -> dict[str, Any]:
        with self._lock:
            self._forget_silent()
            if name not in self._visitors:
                self._visitors[name] = Visitor()
                self._log.add("page here")
            visitor = self._visitors[name]
            if command == STOP:
                self._command = STOP
                self._turned_by = self._requested_by = ""
                for other in self._visitors.values():
                    other.drive = other.turn = 0
                    other.armed = False
            if sequence <= visitor.sequence:
                return self._shown
            visitor.sequence = sequence
            visitor.seen = time.monotonic()
            if self._command == STOP:
                return self._shown
            if not visitor.armed:
                visitor.armed = drive == turn == 0 and not command
                if visitor.armed:
                    visitor.pull.just_pulled(0)
                return self._shown
            visitor.drive, visitor.turn = drive, turn
            if visitor.pull.just_pulled(drive):
                self._command = TURN_AROUND
                self._turned_by = self._requested_by = name
            if command in (HOME, HUNT):
                self._command = command
                self._requested_by = name
        return self._shown

    def next_picture(self, after: str) -> tuple[str, bytes, str] | None:
        """Wait for a picture newer than the one the page has."""
        deadline = time.monotonic() + 1
        while self._camera and time.monotonic() < deadline:
            frame, stamp, seen = self._picture
            taken = str(stamp)
            if frame and taken != after and 0 <= time.monotonic() - stamp < 1.5:
                with self._encoding:
                    if self._encoded[0] != taken:
                        self._encoded = taken, jpeg(frame)
                    return taken, self._encoded[1], seen
            time.sleep(0.01)
        return None


class _Server(ThreadingHTTPServer):
    allow_reuse_address = False  # on Windows this would let two programs share the port
    daemon_threads = True
    log: Log

    def handle_error(self, request: Any, client_address: Any) -> None:
        if not isinstance(sys.exception(), ConnectionError):  # a phone leaving is no error
            self.log.add("page error", kind=type(sys.exception()).__name__)


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True
    timeout = 20

    def __init__(
        self, page: WebPage, request: Any, client_address: Any, server: socketserver.BaseServer
    ) -> None:
        self._page = page
        super().__init__(request, client_address, server)

    def log_message(self, format: str, *args: Any) -> None:
        pass  # there is no console to write to, and the address holds the key

    def do_GET(self) -> None:
        asked = self._asked()
        if asked == "":  # typed without the last slash
            self._send(301, extra={"Location": f"/{self._page.key}/"})
            return
        name, _, query = (asked or "").partition("?")
        if name == "/":
            self._send(200, "text/html; charset=utf-8", PAGE.read_bytes())
        elif name == "/picture":
            picture = self._page.next_picture(query)
            if picture:
                self._send(200, "image/jpeg", picture[1], {"Picture": picture[0], "Seen": picture[2]})
            else:
                self._send(204)
        else:
            self._refuse(404)

    def do_POST(self) -> None:
        if self._asked() != "/state":
            self._refuse(404)
            return
        try:
            length = int(self.headers["Content-Length"])
            if not 0 < length < 500:
                raise ValueError("wrong length")
            news = json.loads(self.rfile.read(length))
            if isinstance(news, dict) and news.get("command") == STOP:
                # Even an older open page or a malformed stick must be able to stop.
                news = {"page": "stop", "sequence": 0, **news, "drive": 0, "turn": 0}
            name, drive, turn = news["page"], news["drive"], news["turn"]
            sequence = news["sequence"]
            if (not isinstance(name, str) or not 1 <= len(name) <= 20 or type(sequence) is not int
                    or sequence < 0 or any(type(v) not in (float, int) or not -1 <= v <= 1 for v in (drive, turn))):
                raise ValueError("Invalid input")
        except (ValueError, KeyError, TypeError, RecursionError):
            self._refuse(400)
            return
        answer = self._page.hear(name, drive, turn, news.get("command", ""), sequence)
        self._send(200, "application/json", json.dumps(answer).encode())

    def _asked(self) -> str | None:
        """The address after the key, None if the key is wrong."""
        key = self.path[1 : 1 + KEY_LENGTH]
        right = hmac.compare_digest(key.encode(), self._page.key.encode())
        return self.path[1 + KEY_LENGTH :] if right else None

    def _refuse(self, status: int) -> None:
        self.close_connection = True
        self._send(status)

    def _send(
        self, status: int, kind: str = "", body: bytes = b"", extra: dict[str, str] | None = None
    ) -> None:
        self.send_response(status)
        headers = {
            "Cache-Control": "no-store",
            "Referrer-Policy": "no-referrer",
            "X-Content-Type-Options": "nosniff",
            "X-Frame-Options": "DENY",
        }
        if kind:
            headers["Content-Type"] = kind
        if status != 204:
            headers["Content-Length"] = str(len(body))
        if self.close_connection:
            headers["Connection"] = "close"
        for name, value in {**headers, **(extra or {})}.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)


def _key() -> str:
    key = KEY_FILE.read_text().strip() if KEY_FILE.exists() else ""
    if len(key) != KEY_LENGTH or not set(key).issubset(KEY_LETTERS):
        key = "".join(secrets.choice(KEY_LETTERS) for _ in range(KEY_LENGTH))
        KEY_FILE.write_text(key)
        if sys.platform != "win32":
            KEY_FILE.chmod(0o600)
    return key
