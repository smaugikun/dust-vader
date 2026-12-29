"""Plays the hunting lines through the robot's speaker.

Lines without local recordings are skipped.
go2rtc fetches the sound from a small server here and hands it on to the robot.
"""

import struct
import threading
import time
import wave
from fractions import Fraction
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, NamedTuple

import av
import numpy as np

from camera import Camera
from hunt_lines import Line
from robot import Log

SPEAKER_OPENS = 0.1  # seconds
PAUSE = 1.1  # seconds after a sentence
PIECE = 0.04  # seconds; the robot plays what it gets at once, so it must get it in time with the sound
STRENGTH = 0.55  # of the recording; more may make the small speaker crackle
SILENCE = 0.85  # seconds before each sentence, in case the start gets lost


class Format(NamedTuple):
    rate: int  # samples a second


SPEECH_FORMAT = Format(16000)


class Voice:
    def __init__(self, camera: Camera, log: Log) -> None:
        self._camera = camera
        self._log = log
        self._next: Line | None = None
        self._busy = False
        self._cancelled = False
        self.testing = False
        self._paused = False
        self.trouble = ""  # why the last sentence wasn't heard
        self._changed = threading.Condition()
        self._closing = False
        self._sound = Sound()
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), partial(_Server, self._sound))
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        threading.Thread(target=self._talk, daemon=True).start()

    def close(self) -> None:
        with self._changed:
            self._closing = True
            self._sound.clip = None
            self._changed.notify()
        self._server.shutdown()
        self._server.server_close()

    def say(self, line: Line) -> bool:
        """Drop events that arrive while another line is starting or playing."""
        return self._say(line, test=False)

    def test(self, line: Line) -> bool:
        return self._say(line, test=True)

    @property
    def speaking(self) -> bool:
        return self._busy or self._next is not None

    def hush(self) -> None:
        """Stop sending audio and clear queued lines."""
        with self._changed:
            self._cancelled = True
            self._sound.clip = None
            self._next = None
            self.testing = False
            self._changed.notify()

    def _say(self, line: Line, *, test: bool) -> bool:
        with self._changed:
            if self._closing or self.speaking or (self._paused and not test):
                return False
            self._paused = False
            self._cancelled = False
            self.testing = test
            self._next = line
            self._changed.notify()
            return True

    def _talk(self) -> None:
        while True:
            with self._changed:
                self._busy = False
                if self._next is None:
                    self.testing = False
                self._changed.wait_for(lambda: self._closing or self._next)
                if self._closing:
                    return
                self._busy = True
                line, self._next = self._next, None
            if not line.file.exists():
                self.trouble = f"Recording missing: {line.file.name}"
                continue
            try:
                self._play(line.text, _read(line.file), SPEECH_FORMAT)
            except Exception as error:  # whatever goes wrong with a line, the hunt goes on
                self.trouble = "No voice: the sound didn't get to the robot."
                self._log.add("not said", line=line.text, why=repr(error))
                if self._camera.age() > 1:
                    self._pause()

    def _pause(self) -> None:
        with self._changed:
            self._paused = True
            self._sound.clip = None
        self.trouble = "Voice paused: camera interrupted during speech. Stop Hunt and press T to retest."
        self._log.add("voice paused", camera_age=round(self._camera.age(), 2))

    def _play(self, text: str, samples: "Samples", sound: Format) -> None:
        clip = Clip(_encode(samples, sound), sound, threading.Event())
        with self._changed:
            if self._closing or self._cancelled:
                return
            self._sound.clip = clip
        self._camera.play(f"http://127.0.0.1:{self._server.server_port}/{id(clip)}.wav")
        self.trouble = ""
        self._log.add("voice requested", line=text, format=sound)
        until = time.monotonic() + SPEAKER_OPENS + SILENCE + samples.seconds + PAUSE
        while time.monotonic() < until:
            if self._camera.age() > 1:
                self._pause()
                return
            with self._changed:
                if self._changed.wait_for(lambda: self._closing or self._cancelled, 0.1):
                    return
        if not clip.sent.is_set():
            raise OSError("the local audio stream did not finish")
        self._log.add("voice streamed to go2rtc", line=text)


class Samples:
    def __init__(self, values: np.ndarray, rate: int) -> None:
        self.values = values
        self.rate = rate
        self.seconds = len(values) / rate


class Clip(NamedTuple):
    data: bytes
    format: Format
    sent: threading.Event


class Sound:
    """What the robot fetches."""

    clip: Clip | None = None


def _read(file: Path) -> Samples:
    with wave.open(str(file)) as sound:
        if sound.getnchannels() != 1 or sound.getsampwidth() != 2 or not sound.getnframes():
            raise ValueError("Expected non-empty 16-bit mono audio")
        return Samples(np.frombuffer(sound.readframes(sound.getnframes()), np.int16), sound.getframerate())


def _encode(sound: Samples, wanted: Format) -> bytes:
    silence = np.zeros(int(sound.rate * SILENCE), np.int16)
    values = (sound.values * STRENGTH).astype(np.int16)
    frame = av.AudioFrame.from_ndarray(np.concatenate((silence, values))[None], format="s16", layout="mono")
    frame.rate = sound.rate
    resampler = av.AudioResampler(format="s16", layout="mono", rate=wanted.rate)
    frames = [*resampler.resample(frame), *resampler.resample(None)]
    codec = av.CodecContext.create("pcm_s16le", "w")
    codec.rate, codec.layout, codec.format = wanted.rate, "mono", "s16"
    codec.time_base = Fraction(1, wanted.rate)
    return b"".join(bytes(packet) for piece in (*frames, None) for packet in codec.encode(piece))


class _Server(BaseHTTPRequestHandler):
    def __init__(self, sound: Sound, *args: Any) -> None:
        self._sound = sound
        super().__init__(*args)

    def log_message(self, format: str, *args: object) -> None:
        pass

    def do_GET(self) -> None:
        clip = self._sound.clip
        if clip is None or self.path != f"/{id(clip)}.wav":
            self.send_error(404)
            return
        data, sound = clip.data, clip.format
        self.send_response(200)
        self.send_header("Content-Type", "audio/x-wav")
        self.end_headers()
        kind, size = 1, 2
        head = struct.pack("<HHIIHH", kind, 1, sound.rate, sound.rate * size, size, 8 * size)
        piece = int(sound.rate * size * PIECE)
        try:
            self.wfile.write(struct.pack("<4sI8sI", b"RIFF", 36 + len(data), b"WAVEfmt ", len(head)) + head)
            self.wfile.write(struct.pack("<4sI", b"data", len(data)))
            time.sleep(SPEAKER_OPENS)
            began = time.monotonic()
            for number, start in enumerate(range(0, len(data), piece), 1):
                if self._sound.clip is not clip:
                    return
                self.wfile.write(data[start : start + piece])
                time.sleep(max(0.0, began + number * PIECE - time.monotonic()))
            clip.sent.set()
        except ConnectionError:
            pass  # the next sentence has begun, or the camera was closed
