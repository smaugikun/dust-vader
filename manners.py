"""How each character moves on a hunt. The gestures are in hunt_characters.json under "gibanje".

A gesture is a list such as "left 20, right 40, nod, wait 1": turns in degrees, waits in
seconds. The robot can't tilt, so a nod is a tap forward. It only does that with room ahead.
"""

from collections.abc import Callable, Iterator, Sequence
from functools import cache
from typing import NamedTuple

from hunt_lines import CHARACTERS
from robot import FORWARD, LEFT, RIGHT, Button
from steering import STARTS_LATE

NOD = 0.2  # seconds forward, about 5 cm
AFTER_NOD = 0.5
CLOSE = 0.3  # of the picture's width that a person takes up, a bit less than a metre away
TALK_LEVELS = ("Normal", "Chatty", "Quiet")

Steps = Sequence[tuple[str, float]]


class Manner(NamedTuple):
    search: Steps = ()  # when there is no clear route
    spotted: Steps = ()  # already close when first seen
    caught: Steps = ()  # after an approach
    drives: float = 0.0  # seconds after which it rests in a chase, or 0
    rests: float = 0.0
    close: float = CLOSE  # how near it comes
    search_gap: float = 45.0  # seconds since the last line
    reaction_gap: float = 15.0


@cache
def manner_of(character: str, talk: str = "Normal") -> Manner:
    moves = CHARACTERS[character]["gibanje"]
    drives, rests = moves.get("ritem", (0.0, 0.0))
    gestures = [_steps(moves.get(event, "")) for event in ("isce", "te_vidi", "te_ujame")]
    gap = moves["premor"]
    if talk == "Quiet":
        search, reaction = gap * 1.5, gap
    elif talk == "Chatty":
        search, reaction = gap / 2, max(12, gap / 4)
    else:
        search, reaction = gap, max(15, gap / 3)
    return Manner(*gestures, drives, rests, moves.get("blizina", CLOSE), search, reaction)


def perform(
    steps: Steps, turn_speed: float, room: Callable[[], bool]
) -> Iterator[tuple[Button | None, float]]:
    for what, amount in steps:
        if what == "wait":
            yield None, amount
        elif what == "nod":
            if room():
                yield FORWARD, NOD
            yield None, AFTER_NOD
        else:
            yield LEFT if what == "left" else RIGHT, amount / turn_speed + STARTS_LATE


def _steps(text: str) -> Steps:
    steps = []
    for part in filter(None, (part.split() for part in text.split(","))):
        what, amount = part[0], float(part[1]) if len(part) > 1 else 0.0
        if what not in ("left", "right", "wait", "nod"):
            raise ValueError(f"unknown move in hunt_characters.json: {what}")
        steps.append((what, amount))
    return tuple(steps)
