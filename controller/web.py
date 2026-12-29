"""LAN controller. Pair a browser before accepting input or sending camera frames."""

import hmac
import json
import secrets
import socketserver
import sys
import threading
import time
from dataclasses import dataclass, field
from functools import partial
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import TYPE_CHECKING, Any

from controller.camera import Camera, jpeg
from controller.controls import (
    CANCEL,
    HOME,
    HUNT,
    STOP,
    TURN_AROUND,
    VOICE_COMMANDS,
    PullBack,
    sticks_to_buttons,
    together,
)
from controller.robot import Button, Log

if TYPE_CHECKING:
    from drive import Driver

PORT = 8130
PAGE = Path(__file__).with_name("page.html")
PAIR_PAGE = PAGE.with_name("pair.html")
PAIR_ATTEMPTS = 5
PAIR_WINDOW = 60.0


def pairing_code() -> str:
    letters = "abcdefghjkmnpqrstuvwxyz"
    digits = "23456789"
    characters = [secrets.choice(letters), secrets.choice(digits)]
    characters.extend(secrets.choice(letters + digits) for _ in range(6))
    secrets.SystemRandom().shuffle(characters)
    return "".join(characters)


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
        self.code = pairing_code()
        self.session = secrets.token_urlsafe(32)
        self._failures: dict[str, list[float]] = {}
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
        self.address = f"http://{ip}:{self._server.server_port}/"
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def close(self) -> None:
        if self._server:
            self._server.shutdown()
            self._server.server_close()

    def pair(self, address: str, candidate: str) -> int:
        with self._lock:
            cutoff = time.monotonic() - PAIR_WINDOW
            attempts = [t for t in self._failures.get(address, []) if t > cutoff]
            if len(attempts) >= PAIR_ATTEMPTS:
                return 429
            if hmac.compare_digest(self.code.encode(), candidate.strip().lower().encode()):
                self._failures.pop(address, None)
                return 200
            self._failures[address] = [*attempts, time.monotonic()]
            return 403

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

    def show(self, driver: "Driver", can_hunt: bool, trouble: str = "") -> None:
        self._shown = {
            "battery": driver.battery,
            "volume": driver.volume,
            "moving": driver.moving(),
            "message": driver.message,
            "mode": driver.mode,
            "voice": driver.voices.label,
            "language": driver.voices.language,
            "speech": driver.announce,
            "talk": driver.talk,
            "recorded": driver.recorded_voice and self._camera is not None,
            "fan": driver.fan_status,
            "warning": driver.vision_error or trouble,
            "stopUnconfirmed": driver.stop_unconfirmed,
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
            if command in (HOME, HUNT) or (command in VOICE_COMMANDS and not self._command):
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
        pass  # Never log requests containing pairing data.

    def _authorized(self) -> bool:
        cookies = SimpleCookie()
        try:
            cookies.load(self.headers.get("Cookie", ""))
        except CookieError:
            return False
        session = cookies.get("dust_vader")
        return session is not None and hmac.compare_digest(session.value.encode(), self._page.session.encode())

    def do_GET(self) -> None:
        name, _, query = self.path.partition("?")
        if name == "/":
            file = PAGE if self._authorized() else PAIR_PAGE
            self._send(200, "text/html; charset=utf-8", file.read_bytes())
        elif not self._authorized():
            self._refuse(403)
        elif name == "/picture":
            picture = self._page.next_picture(query)
            if picture:
                self._send(200, "image/jpeg", picture[1], {"Picture": picture[0], "Seen": picture[2]})
            else:
                self._send(204)
        else:
            self._refuse(404)

    def do_POST(self) -> None:
        if self.path not in ("/pair", "/state"):
            self._refuse(404)
            return
        origin = self.headers.get("Origin")
        if origin and origin != self._page.address.rstrip("/"):
            self._refuse(403)
            return
        if self.path == "/state" and not self._authorized():
            self._refuse(403)
            return
        try:
            length = int(self.headers["Content-Length"])
            if not 0 < length < 500:
                raise ValueError("wrong length")
            news = json.loads(self.rfile.read(length))
            if not isinstance(news, dict):
                raise ValueError("Invalid request")
            if self.path == "/pair":
                if not isinstance(news.get("code"), str):
                    raise ValueError("Invalid code")
                status = self._page.pair(self.client_address[0], news["code"])
                if status != 200:
                    self._refuse(status)
                    return
                self._send(204, extra={"Set-Cookie": f"dust_vader={self._page.session}; HttpOnly; SameSite=Strict; Path=/"})
                return
            if news.get("command") == STOP:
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
