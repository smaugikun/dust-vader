"""How far the robot can drive in each direction, judged from its camera picture.

A small AI estimates how far away everything in the picture is. It is trained on
pictures from eye height, so its distances are corrected by the floor right in front:
how far away that is follows from the camera's height.
"""

import math
import threading
from collections import deque
from pathlib import Path
from typing import NamedTuple

import av
import numpy as np

from camera import Camera
from robot import Log
from steering import CAMERA_HEIGHT, VIEW
from vision_gpu import VisionModel

MODEL = Path(__file__).with_name("depth_anything_v2_indoor.onnx")
SIZE = 392, 224
MEAN = np.array([0.485, 0.456, 0.406], np.float32)
SPREAD = np.array([0.229, 0.224, 0.225], np.float32)

DIRECTIONS = range(-35, 36, 5)  # degrees to the right
HALF_ROBOT = 0.19  # metres, with a little to spare
LOWEST = 0.025  # metres; it climbs over anything lower
ROBOT_HEIGHT = 0.12
SPECKS = 5  # points of an obstacle that may be mistakes
FARTHEST = 4.0
# From this close to the floor it takes far things for nearer than they are.
MEASURED = [0.0, 0.25, 0.4, 0.63, 0.8, 1.05, 1.6]
TRULY = [0.0, 0.25, 0.5, 0.9, 1.5, 2.6, FARTHEST]

COMPARED_OVER = 0.6  # seconds between the two pictures compared


class Sight(NamedTuple):
    free: dict[int, float]  # metres until something is in the way, by direction
    change: float | None  # grey levels between two pictures; under 0.6 standing still, over 5 driving
    taken: float
    frame: av.VideoFrame
    ahead: np.ndarray  # metres straight ahead, for each point of a small picture


class Eyes:
    @staticmethod
    def is_set_up() -> bool:
        return MODEL.exists()

    def __init__(self, camera: Camera, log: Log) -> None:
        self.sight: Sight | None = None
        self._camera = camera
        self._log = log
        self.model = VisionModel(MODEL, SIZE, dynamic=True)
        self.failed = False
        self._stopping = threading.Event()
        self._lock = threading.Lock()

    def start(self) -> None:
        self.stop()
        self.sight = None
        self._stopping = threading.Event()
        threading.Thread(target=self._look, args=(self._stopping,), daemon=True).start()

    def stop(self) -> None:
        with self._lock:
            self._stopping.set()
            self.sight = None

    def _look(self, stopping: threading.Event) -> None:
        change = Change()
        for frame, taken in self._camera.frames(stopping, self._log, "depth"):
            try:
                moved = change.since_before(frame, taken)
                ahead = distances(self.model, frame)
                sight = Sight(free_ways(ahead), moved, taken, frame, ahead)
            except Exception as error:
                self._log.add("GPU inference failed", model="depth", why=repr(error))
                self.failed = True
                return
            with self._lock:
                if stopping.is_set():
                    return
                self.sight = sight


class Change:
    """How much the picture changes."""

    def __init__(self) -> None:
        self._past: deque[tuple[float, np.ndarray]] = deque(maxlen=40)

    def since_before(self, frame: av.VideoFrame, taken: float) -> float | None:
        small = frame.reformat(64, 36, format="gray").to_ndarray().astype(np.float32)
        self._past.append((taken, small))
        for then, picture in reversed(self._past):
            if taken - then >= COMPARED_OVER:
                return float(np.abs(small - picture).mean()) if taken - then < 2 * COMPARED_OVER else None
        return None


STRIP = range(-38, 39)  # degrees


def strip(frame: av.VideoFrame) -> np.ndarray:
    """The picture with a column for each degree. Holds only what tells directions apart, so not the floor's edge."""
    grey = frame.reformat(320, 60, format="gray").to_ndarray().astype(np.float32)
    across = np.tan(np.radians(STRIP)) / math.tan(math.radians(VIEW / 2))
    columns = grey[:, ((across + 1) / 2 * 319).round().astype(int)]
    different: np.ndarray = columns - columns.mean(1, keepdims=True)
    return different


def still_to_turn(first: np.ndarray, now: np.ndarray) -> tuple[int, float]:
    """How many degrees to the right until the first picture is there again, and how alike they are, up to 1."""
    likeness = {}
    for turn in range(-30, 31):
        one, other = first[:, max(0, -turn) : len(STRIP) - turn], now[:, max(0, turn) : len(STRIP) + turn]
        one, other = one[:, : other.shape[1]], other[:, : one.shape[1]]
        likeness[turn] = float((one * other).sum() / (np.linalg.norm(one) * np.linalg.norm(other) + 1e-6))
    best = max(likeness, key=lambda turn: likeness[turn])
    return best, likeness[best]


def distances(model: VisionModel, frame: av.VideoFrame) -> np.ndarray:
    """Metres straight ahead, for each point of a small picture."""
    picture = frame.reformat(*SIZE, format="rgb24").to_ndarray().astype(np.float32)
    picture /= 255
    picture -= MEAN
    picture /= SPREAD
    ahead = model.infer(picture.transpose(2, 0, 1)[None])
    if ahead.shape != SIZE[::-1] or np.min(ahead) <= 0:
        raise ValueError("Invalid metric depth frame")
    corrected: np.ndarray = ahead * np.median(_FLOOR / np.maximum(ahead[_NEAR], 0.001))
    if not np.isfinite(corrected).all():
        raise ValueError("Invalid depth calibration")
    return corrected


def free_ways(ahead: np.ndarray) -> dict[int, float]:
    aside, height = _ASIDE * ahead, CAMERA_HEIGHT - _DOWN * ahead
    in_the_way = (height > LOWEST) & (height < ROBOT_HEIGHT)
    aside, ahead = aside[in_the_way], ahead[in_the_way]
    free = {}
    for direction in DIRECTIONS:
        sin, cos = math.sin(math.radians(direction)), math.cos(math.radians(direction))
        along = (aside * sin + ahead * cos)[np.abs(aside * cos - ahead * sin) < HALF_ROBOT]
        along = along[along > 0]
        if len(along) > SPECKS:
            along.partition(SPECKS)
        free[direction] = (
            float(np.interp(along[SPECKS], MEASURED, TRULY)) if len(along) > SPECKS else FARTHEST
        )
    return free


def opening(ahead: np.ndarray, left: float, right: float) -> float:
    """Metres to an opening in a wall, from the wall beside it. Its edges are parts of the picture's width."""
    width, height = SIZE
    beside = [
        slice(max(0, int((left - 0.05) * width)), max(0, int((left - 0.01) * width))),
        slice(int((right + 0.01) * width), int((right + 0.05) * width)),
    ]
    walls = [ahead[int(0.35 * height) : int(0.48 * height), part] for part in beside]
    metres = [float(np.median(wall)) for wall in walls if wall.size]
    return float(np.interp(np.mean(metres), MEASURED, TRULY)) if metres else FARTHEST


def _slopes() -> tuple[np.ndarray, np.ndarray]:
    """How far to the right and down each point of the picture is, per metre ahead."""
    width, height = SIZE
    edge = math.tan(math.radians(VIEW / 2))
    across = ((np.arange(width) + 0.5) / width * 2 - 1) * edge
    down = ((np.arange(height) + 0.5) / height * 2 - 1) * edge * 9 / 16
    aside, below = np.meshgrid(across, down)
    return aside.astype(np.float32), below.astype(np.float32)


_ASIDE, _DOWN = _slopes()
_NEAR = _DOWN > 0.22
_FLOOR = CAMERA_HEIGHT / _DOWN[_NEAR]
