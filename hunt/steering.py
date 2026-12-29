"""Turning a place in the picture into a direction, and keeping count of the robot's own turns."""

import math
from collections import deque

from controller.robot import LEFT, RIGHT, Button

# Measured from the picture on 26 December 2026
VIEW = 78.0  # degrees the picture shows from left to right
PICTURE_DELAY = 0.2  # seconds
STARTS_LATE = 0.15  # seconds of turning lost after pressing a button
CAMERA_HEIGHT = 0.09  # metres above the floor, roughly; it looks straight ahead

TURN_FROM = 10.0  # degrees off before it turns
TURN_TO = 3.0


def aside(x: float) -> float:
    """Degrees from straight ahead. -1 is the left edge of the picture, 1 the right."""
    return math.degrees(math.atan(x * math.tan(math.radians(VIEW / 2))))


def across(degrees: float) -> float:
    """Where in the picture's width a direction is: 0 is the left edge, 1 the right."""
    return (math.tan(math.radians(degrees)) / math.tan(math.radians(VIEW / 2)) + 1) / 2


def apart(one: float, other: float) -> float:
    """Degrees between two headings, the short way round."""
    return abs((one - other + 180) % 360 - 180)


class Heading:
    """Which way the robot points, counted from the buttons held. Right is positive."""

    def __init__(self) -> None:
        self.degrees = 0.0
        self._held: Button | None = None
        self._since = 0.0
        self._past: deque[tuple[float, float]] = deque(maxlen=400)

    def count(self, now: float, held: Button | None, turn_speed: float) -> None:
        if held != self._held:
            self._held, self._since = held, now
        if held in (LEFT, RIGHT) and self._past and now - self._since > STARTS_LATE:
            turned = (now - self._past[-1][0]) * turn_speed
            self.degrees += turned if held == RIGHT else -turned
        self._past.append((now, self.degrees))

    def shift(self, by: float) -> None:
        """Correct the count, also for the time before."""
        self.degrees += by
        self._past = deque(((then, degrees + by) for then, degrees in self._past), maxlen=self._past.maxlen)

    def at(self, moment: float) -> float:
        for then, degrees in reversed(self._past):
            if then <= moment:
                return degrees
        return self._past[0][1] if self._past else 0.0

    def in_picture(self, x: float, taken: float) -> float:
        """The heading of something at x in a picture that came in at this time."""
        return self.at(taken - PICTURE_DELAY) + aside(x)
