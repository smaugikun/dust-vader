"""The robot's live picture, through go2rtc.

go2rtc fetches the video from the robot and hands it on, only within this PC.
Xiaomi's cloud is asked for new keys on every connection; the video itself
comes over the home network.
"""

import base64
import http.client
import json
import os
import secrets
import socket
import subprocess
import threading
import time
import urllib.parse
from fractions import Fraction
from pathlib import Path

import av

from controller import ROOT
from controller.children import end_with_controller
from controller.robot import CONFIG

PROGRAM = ROOT / "go2rtc" / ("go2rtc.exe" if os.name == "nt" else "go2rtc")
PICTURE_SIZE = 960, 540  # for the phone page and the vision AI


def speaker_env() -> dict[str, str]:
    libs = Path(av.__file__).resolve().parents[1] / "av.libs"
    dll = next(libs.glob("libopus-*.dll"), None)
    # A missing library must never fall back to the noisy AAC experiment.
    return {
        "VACUUM_OPUS_DLL": str(dll or libs / "libopus-missing.dll") if os.name == "nt" else "libopus.so.0",
        "VACUUM_OPUS_MS": "40",
        "VACUUM_CALL_AUDIO": "1",
        "VACUUM_SPLIT_AUDIO": "0",
    }


class Camera:
    def __init__(self) -> None:
        config = json.loads(CONFIG.read_bytes())
        port, self._control_port = _free_port(), _free_port()
        password = secrets.token_urlsafe(24)
        self._login = "Basic " + base64.b64encode(f"window:{password}".encode()).decode()
        account = f"{config['user_id']}:{config['server']}@{config['ip']}"
        settings = {
            "api": {
                "listen": f"127.0.0.1:{self._control_port}",
                "username": "window",
                "password": "${CONTROL_PASSWORD}",
                "local_auth": True,
                "allow_paths": ["/api/streams"],
            },
            "rtsp": {"listen": f"127.0.0.1:{port}"},
            "webrtc": {"listen": ""},
            "srtp": {"listen": ""},
            "log": {"level": "warn"},
            "xiaomi": {config["user_id"]: "${XIAOMI_PASS_TOKEN}"},
            "streams": {
                "robot": f"xiaomi://{account}?did={config['did']}&model={config['model']}&audio=0&speaker=1"
            },
        }
        # go2rtc fills in the variables only when the settings come from a file.
        settings_file = PROGRAM.with_name("go2rtc.yaml")
        settings_file.write_text(json.dumps(settings, indent=2), encoding="utf-8")
        if os.name != "nt":
            settings_file.chmod(0o600)
        # The bridge may include account details in diagnostics.
        self._go2rtc = subprocess.Popen(
            [str(PROGRAM), "-config", str(settings_file)],
            env={
                **os.environ,
                **speaker_env(),
                "XIAOMI_PASS_TOKEN": config["pass_token"],
                "CONTROL_PASSWORD": password,
            },
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            # It needs little, but on time: a busy PC would break up the sound.
            creationflags=(subprocess.CREATE_NO_WINDOW | subprocess.HIGH_PRIORITY_CLASS)
            if os.name == "nt"
            else 0,
        )
        end_with_controller(self._go2rtc)  # if it can't, only a crash leaves go2rtc running
        self._url = f"rtsp://127.0.0.1:{port}/robot?video"
        self._closing = threading.Event()
        self._published = threading.Condition()
        self.frame: av.VideoFrame | None = None
        self.frame_time = 0.0
        self._thread = threading.Thread(target=self._read, daemon=True)
        self._thread.start()

    @staticmethod
    def is_set_up() -> bool:
        return PROGRAM.is_file() and bool(json.loads(CONFIG.read_bytes()).get("pass_token"))

    def age(self) -> float:
        """Seconds since the last picture."""
        return time.monotonic() - self.frame_time

    def snapshot(self) -> tuple[av.VideoFrame | None, float]:
        with self._published:
            return self.frame, self.frame_time

    def frames(self, stopping: threading.Event, log, worker: str):
        """Wake each vision worker on publication. Never queue older frames."""
        last = 0.0
        began = time.monotonic()
        latency = []
        while not stopping.is_set() and not self._closing.is_set():
            with self._published:
                self._published.wait_for(
                    lambda previous=last: self.frame_time != previous or stopping.is_set() or self._closing.is_set(),
                    timeout=0.1,
                )
                if stopping.is_set() or self._closing.is_set():
                    return
                if self.frame_time == last or self.frame is None:
                    continue
                frame, last = self.frame, self.frame_time
            yield frame, last
            now = time.monotonic()
            latency.append((now - last) * 1000)
            if now - began >= 10:
                try:
                    log.add(
                        "vision timing", worker=worker, frames=len(latency),
                        seconds=round(now - began, 3), mean_ms=round(sum(latency) / len(latency), 2),
                    )
                except OSError:
                    pass  # A failed timing sample must not stop perception.
                began = now
                latency.clear()

    def play(self, sound: str) -> None:
        """Play a sound from this address on the robot. Needs go2rtc as built for its speaker, see go2rtc/speaker.patch."""
        if self.age() > 2:
            raise OSError("the robot isn't connected")
        connection = http.client.HTTPConnection("127.0.0.1", self._control_port, timeout=10)
        try:
            address = "/api/streams?" + urllib.parse.urlencode({"dst": "robot", "src": sound})
            connection.request("POST", address, headers={"Authorization": self._login})
            answer = connection.getresponse()
            if answer.status != 200:
                raise OSError(f"go2rtc answered {answer.status}")
        except http.client.HTTPException as error:
            raise OSError(repr(error)) from error
        finally:
            connection.close()

    def close(self) -> None:
        self._closing.set()
        with self._published:
            self._published.notify_all()
        self._thread.join(5)  # leaving the stream first lets go2rtc tell the robot to stop filming
        time.sleep(0.3)
        self._go2rtc.terminate()
        try:
            self._go2rtc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self._go2rtc.kill()
            self._go2rtc.wait()

    def _read(self) -> None:
        options = {"rtsp_transport": "tcp", "fflags": "nobuffer", "flags": "low_delay"}
        while not self._closing.wait(1):
            try:
                with av.open(self._url, options=options, timeout=20) as stream:
                    video = stream.streams.video[0]
                    video.thread_type = "SLICE"  # frame threads would add delay
                    for frame in stream.decode(video):
                        if self._closing.is_set():
                            return
                        if frame.format.name not in ("yuv420p", "yuvj420p"):
                            frame = frame.reformat(format="yuv420p")
                        with self._published:
                            self.frame, self.frame_time = frame, time.monotonic()
                            self._published.notify_all()
            except (av.FFmpegError, OSError, IndexError):
                pass  # reconnect after a stalled stream


def _free_port() -> int:
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port: int = free.getsockname()[1]
        return port


def jpeg(frame: av.VideoFrame, size: tuple[int, int] = PICTURE_SIZE) -> bytes:
    codec = av.CodecContext.create("mjpeg", "w")
    codec.width, codec.height = size
    codec.pix_fmt = "yuvj420p"
    codec.time_base = Fraction(1, 30)
    codec.options = {"qmin": "5", "qmax": "5"}
    small = frame.reformat(*size, format="yuvj420p")
    small.pts = None
    return b"".join(bytes(packet) for packet in codec.encode(small))
