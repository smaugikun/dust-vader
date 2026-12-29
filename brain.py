"""The robot's brain on a hunt: a language model that sees the picture and decides.

The robot searches open floor and scans for ways out of each room. It stops
to check possible sightings before continuing the scan or giving chase.
"""

import math
import re
import time
from collections import deque
from collections.abc import Callable, Generator, Iterator
from concurrent.futures import Future
from typing import Any, NamedTuple, Protocol

import av
import numpy as np

from camera import PICTURE_SIZE, jpeg
from exploration import Search
from eyes import FARTHEST, Eyes, Sight, opening, still_to_turn, strip
from floorplan import FloorPlan
from hunt_lines import LOST, SEARCH, START
from manners import Manner, Steps, perform
from mind import QWEN_35
from robot import FORWARD, LEFT, LOGS, RIGHT, Button, Log
from steering import (
    CAMERA_HEIGHT,
    PICTURE_DELAY,
    STARTS_LATE,
    TURN_TO,
    VIEW,
    Heading,
    across,
    apart,
    aside,
)

STOP_AT = 0.45  # metres; the way ahead has to be freer than this
WORTH_IT = 0.8  # metres; it doesn't set off for less
NEXT_TO = 15  # degrees; closer than this it's the same way
NOWHERE = 0.4  # metres; a drive that ends sooner isn't tried again from there
DETOUR = 35  # degrees it may turn aside while driving
DETOURS = 4  # in one drive
TOO_OLD = 0.6  # seconds
SETTLES = 0.15  # seconds until the robot stands still

LONGEST_DRIVE = 12.0  # seconds
BEYOND = 0.6  # metres it drives on behind a doorway
THERE = 0.35  # metres from where it wanted to go
TRIES = 5  # to get to a doorway round what's in the way
MIN_PROGRESS = 0.15  # metres closer after a detour and another approach
SPEED = 0.25  # metres a second, roughly
MOVING = 1.5  # grey levels; the picture changes by 0.5 at most when standing, by 5 when driving
STUCK_AFTER = 1.5  # seconds
ROUND = 5.0  # seconds it drives past what's between it and a person
ROUNDS = 6  # tries to get to a person, then it leaves them alone for a while
PERSON_WIDE = 0.5  # metres
PERSON_SCORE = 0.4  # single-frame threshold shared with the detector

PLACES = [
    "top left",
    "top middle",
    "top right",
    "bottom left",
    "bottom middle",
    "bottom right",
]  # on the sheet
PICTURES = len(PLACES)  # all the way round
# The robot turns a bit faster or slower than measured by hand, so it has gone round when it sees
# the first picture again.
ROUND_AT_MOST = 410  # degrees counted
SAME_PICTURE = 0.8  # likeness
SMALL = 480, 270
BEEN = 0.7  # metres around a place it has been to
THINKS_AT_MOST = 15.0  # seconds
SEARCHES_AT_MOST = 8.0  # seconds for all pictures, once it has turned round
ROOM_WAIT = 1.5  # maximum extra pause for an optional description after turning
REMEMBERS = 8  # moves
NOT_A_PERSON_FOR = 5.0  # seconds after two negative checks
REPEAT_WINDOW = 60.0
RECHECK_AFTER = 45.0
SAME_TARGET = 15.0  # degrees around a possible sighting
FINDER_NEEDS = 0.8  # seconds to see someone again after a turn
SCOUT = 0.75  # metres to change viewpoint before scanning
PEEK_RANGE = 1.05  # metres from a side opening
PEEK_SECONDS = 1.8  # time facing into a side room

ROOMS = ["living room", "kitchen", "bedroom", "bathroom", "hallway", "dining room", "office", "other"]

IS_IT_A_PERSON = (
    "Is the central subject a real human? Require visible human anatomy. Chair legs, casters, "
    "seat cushions, loose shoes, clothing, pictures and screens do not count. If uncertain answer false."
)
CHECK_AGAIN = (
    "Look closely at the candidate near the {position} of this floor-level image. "
    "Are there human legs, feet or other visible parts of a real person standing or sitting there? "
    "Look for anatomy and posture, even if only partially visible. Exclude furniture legs, "
    "unworn shoes, clothing lying around, pictures and screens."
)
WAYS_OUT = (
    "This is the view of a small robot on the floor of a home. Find every way out of this room that it could drive "
    "through: open doorways, passages, hallway openings, the gap beside a half-open door. Closed doors, windows, "
    "mirrors, walls and furniture are not ways out. Answer with ways: for each its bounding box [x1, y1, x2, y2] from "
    "0 to 1000 and what is behind it, in at most 4 words. Empty if there is none."
)
if QWEN_35:
    WAYS_OUT = (
        "Report only open doorways or passages that lead into a different space. The floor must visibly "
        "continue through the opening, past the wall. A flat wall above the floor, a closed door, a panel, "
        "a window, or a gap under furniture is never an exit. If uncertain, return an empty ways array. "
        "For each confirmed opening, give box [x1,y1,x2,y2] on a 0 to 1000 scale and behind in up to four words."
    )
WAYS_ANSWER: dict[str, Any] = {
    "ways": {
        "type": "array",
        "maxItems": 3,
        "items": {
            "type": "object",
            "properties": {
                "box": {"type": "array", "items": {"type": "integer"}, "minItems": 4, "maxItems": 4},
                "behind": {"type": "string"},
            },
            "required": ["box", "behind"],
        },
    }
}

DOOR_HEIGHT = 2.0  # metres
# The model sometimes returns the opposite of the prompt, or labels furniture as a passage.
NOT_AN_EXIT = re.compile(
    r"\b(closed|shut|blocked)\b|\b(wall|mirror|window|shelves|shelf|wardrobe|cabinet)$"
    r"|^(empty space|open floor|floor)$",
    re.IGNORECASE,
)
GOAL_SIZE = 0.4, 0.3  # metres wide and high
GOAL_AT_MOST = 2.0  # metres away; it's shown there when it drives over open floor
SHOWN_FROM = 1.0  # metres; doorways it saw from farther away aren't shown, there may be walls between
SHOWN_FOR = 0.6  # seconds after the finder has seen a person

Move = tuple[Button | None, float]
Spot = tuple[float, float]


class Sees(Protocol):
    @property
    def person(self) -> Any: ...


class PersonCheck(NamedTuple):
    heading: float
    since: float
    answer: Future[dict[str, Any]] | None  # None while waiting for a fresh view
    retry: bool = False
    require_both: bool = False
    first_positive: bool = False


class Mark(NamedTuple):
    """Something the brain sees. Its edges are parts of the picture's width and height."""

    left: float
    top: float
    right: float
    bottom: float
    text: str
    kind: str  # doorway, goal, person or nobody


class Door(NamedTuple):
    """A way out of the room that the brain sees, to show it in the picture."""

    at: Spot
    behind: str
    width: float  # metres
    seen_from: Spot


class Place(NamedTuple):
    x: float
    y: float
    heading: float


class View(NamedTuple):
    sight: Sight
    heading: float
    ways_out: "Future[dict[str, Any]] | None"  # None when no heading has clearance


class Way(NamedTuple):
    heading: float
    metres: float  # free
    behind: str  # what the brain saw there; empty for open floor
    picture: str  # where on the sheet
    known: bool  # it has been there
    goal: tuple[float, float] | None = None  # a place behind the doorway

    def __str__(self) -> str:
        what = f"way out to: {self.behind}" if self.behind else "open floor"
        been = "you have been there" if self.known else "new"
        return f"{what}, {self.picture} picture, free for {self.metres:.1f} m, {been}"

    def sort_key(self) -> tuple[bool, bool, float]:
        return not self.known, bool(self.behind), self.metres


class Brain:
    def __init__(
        self,
        mind: Any,
        eyes: Eyes,
        sees: Sees,
        log: Log,
        say: Callable[[str], bool],
        speaking: Callable[[], bool] = lambda: False,
        manner: Callable[[], Manner] = Manner,
    ) -> None:
        self.chasing = False
        self.thought = ""
        self.saw = ""  # what the brain said it sees
        self._mind = mind
        self._eyes = eyes
        self._sees = sees
        self._log = log
        self._say = say
        self.manner = manner
        self.speaking = speaking  # a line is playing, so it starts no other
        self.inventory = (None, {})
        self.map_ready = False
        self.floor = None

    @property
    def heading_degrees(self) -> float:
        return self._heading.degrees

    @property
    def failed(self) -> bool:
        return bool(self._mind.failed or not self._mind.running or self._check_failures >= 2)

    @property
    def depth_failed(self) -> bool:
        return self._eyes.failed

    def start(self) -> None:
        self.search = Search(self.inventory, LOGS)
        self.floor = FloorPlan.load(LOGS, self.inventory) if self.map_ready else None
        if self.floor:
            self._log.add("Xiaomi floor loaded", openings=len(self.floor.doors) // 2)
        self.last_person = None
        self.chasing = False
        self.thought = "Waking up my brain ..."
        self.saw = ""
        self._heading = Heading()
        self._clock: Callable[[], float] = time.monotonic
        self._doors: list[Door] = []
        self._side_doors: list[tuple[Spot, str]] = []
        self._checked_doors: list[Spot] = []
        self._going_to: tuple[Spot, str] | None = None  # and what is there
        self._x = self._y = 0.0
        self._path: list[tuple[float, float]] = [(0.0, 0.0)]  # a point every half metre
        self._did: deque[str] = deque(maxlen=REMEMBERS)
        self._rooms: deque[str] = deque(maxlen=REMEMBERS)
        self._spoke = -math.inf
        self._blocked: list[Place] = []
        self._goals: list[Spot] = []  # doorway goals actually reached
        self._no_person: list[tuple[Place, float, float]] = []  # viewpoint, checked, expiry
        self._blocked_tracks: deque[tuple[float, Spot]] = deque(maxlen=6)
        self._prediction: tuple[float, Spot, float] | None = None
        self._looked_until = 0.0  # people seen before this are dealt with
        self._behind: tuple[float, float] | None = None  # where the person is that it can't get to
        self._found: float | None = None  # the heading of someone the brain has recognised
        self._asking: PersonCheck | None = None
        self._check_failures = 0
        self._faster = 1.0  # than measured by hand
        self._rounds = 0
        self._side = 1  # on which it goes round: 1 is right, -1 left
        if self._mind.failed or not self._mind.running:
            self._mind.start()  # it normally loads when the controller opens and stays loaded
        self._eyes.start()

    def stop(self) -> None:
        self._mind.forget()  # the next hunt asks its own questions
        self._eyes.stop()

    def close(self) -> None:
        self._mind.stop()
        self._eyes.stop()

    def fresh_depth(self, now: float) -> bool:
        sight = self._eyes.sight
        return sight is not None and 0 <= now - sight.taken < TOO_OLD

    def clear_ahead(self, now: float) -> bool:
        """The reflex that stops it, whatever the brain said."""
        sight = self._eyes.sight
        return (sight is not None and 0 <= now - sight.taken < TOO_OLD
                and STOP_AT < sight.free.get(0, 0) <= FARTHEST)

    def room_to_approach(self, now: float) -> bool:
        sight = self._eyes.sight
        return (sight is not None and 0 <= now - sight.taken < 0.25
                and STOP_AT + 0.20 < sight.free.get(0, 0) <= FARTHEST)

    def room_to_pounce(self, now: float) -> bool:
        sight = self._eyes.sight
        return (
            sight is not None
            and 0 <= now - sight.taken < 0.25
            and all(1.5 < sight.free.get(angle, 0) <= FARTHEST for angle in (-10, 0, 10))
        )

    def stalled(self, now: float, driving_since: float) -> bool:
        sight = self._eyes.sight
        return (
            now - driving_since > STUCK_AFTER
            and sight is not None
            and now - sight.taken < TOO_OLD
            and sight.change is not None
            and sight.change < MOVING
        )

    @property
    def faster(self) -> float:
        """How much faster the robot turns than was measured by hand."""
        return self._faster

    def lost(self, now: float, why: str) -> None:
        self._log.add("chase ended", why=why)
        self.chasing = False
        self._found = self._asking = None
        self._looked_until = now
        self._did.append(why)

    def cant_get_to(self, now: float, heading: float, width: float) -> None:
        """The person chased is behind something. Width is how much of the picture they take up."""
        self.lost(now, "saw a person, but something was in the way")
        self._behind = self._estimated_position(heading, width)
        if any(now - t < REPEAT_WINDOW and math.dist(self._behind, at) < BEEN
               for t, at in self._blocked_tracks):
            self.dismiss(now, heading)
        else:
            self._blocked_tracks.append((now, self._behind))

    def dismiss(self, now: float, heading: float) -> None:
        """Break a stationary or repeatedly obstructed track without another detour."""
        if self.chasing:
            self.lost(now, "stationary track timeout")
        self.last_person = self._behind = self._prediction = None
        self._leave_alone(heading, prolonged=True)
        self.thought = "Resuming patrol. Checking other exits."

    def _estimated_position(self, heading: float, width: float) -> Spot:
        metres = PERSON_WIDE / (2 * math.tan(math.radians(VIEW / 2)) * max(0.01, width))
        return _ahead(Place(self._x, self._y, heading), heading, min(metres, FARTHEST))

    def remember_direction(self, now: float, heading: float, width: float, drift: float) -> None:
        self.last_person = heading
        self._prediction = now + 35, self._estimated_position(heading, width), max(-35, min(35, drift))

    def _predicted_bearing(self) -> float | None:
        """Adjust the estimated direction for travel since the sighting."""
        if not self._prediction:
            return None
        until, spot, drift = self._prediction
        if self._clock() >= until or math.dist(spot, (self._x, self._y)) < BEEN:
            return None
        return self._towards(spot) + drift

    def drove(self, seconds: float, heading: float) -> None:
        self._x += SPEED * seconds * math.sin(math.radians(heading))
        self._y += SPEED * seconds * math.cos(math.radians(heading))
        if math.dist(self._path[-1], (self._x, self._y)) > 0.5:
            self._path.append((self._x, self._y))

    def say(self, event: str) -> bool:
        now = self._clock()
        manner = self.manner()
        gap = manner.search_gap if event == SEARCH else manner.reaction_gap
        if self.speaking() or now - self._spoke < gap or not self._say(event):
            return False
        self._spoke = now
        return True

    def _remark(self, event: str) -> Iterator[Move]:
        """Speak at a search stop only if nobody needs checking. It goes on while the line plays."""
        yield from self._check_people()
        if self._found is None and self.fresh_depth(self._clock()):
            self.say(event)

    def moves(self, heading: Heading, clock: Callable[[], float], turn_speed: float) -> Iterator[Move]:
        """What to do next, and for how long. Ends when the brain has decided to chase someone."""
        self._heading, self._clock, self._turn_speed = heading, clock, turn_speed
        starting = not self._did
        if starting:
            self.say(START)  # it sets off while the greeting plays
            self._did.append("started the hunt")
        while not self._mind.ready:
            yield None, 0.05
        while True:
            target = self.last_person
            if target is not None:
                self.last_person = None
                yield from self._scan_last_sighting(target)
            if self._behind:
                goal = self._behind
                self._behind = None
                yield from self._go_round(goal)
                # The finder can lag behind depth. Give the confirmed target time to reappear.
                if (yield from self._reacquire(self._towards(goal))):
                    yield from self._check_people()
            yield from self._check_people()
            if (starting or target is not None) and self._found is None:
                if starting and target is None:
                    yield from self._scout()
                if target is not None and self._found is None:
                    yield from self._settle()
                    yield from self._remark(LOST)
                yield from self._check_people()
            starting = False
            if self._found is None:
                self._rounds = 0
                yield from self._go_somewhere()
            elif (yield from self._go_after(self._found)):
                self._rounds = 0
                self._prediction = None
                self.chasing = True
                return

    def _scan_last_sighting(self, target: float) -> Iterator[Move]:
        """Look back, then check the likely direction of travel once before a full scan."""
        self._looked_until = self._clock()
        self.thought = "Checking the last place I saw you."
        yield from self._watch_turn(target)
        if self._found is not None:
            return
        if (yield from self._reacquire(target)):
            yield from self._check_people()
        predicted = self._predicted_bearing()
        if self._found is not None or predicted is None or apart(target, predicted) < NEXT_TO:
            return
        self.thought = "Looking in the direction you went."
        yield from self._watch_turn(predicted)
        if self._found is None and (yield from self._reacquire(predicted)):
            yield from self._check_people()

    def _scout(self) -> Iterator[Move]:
        """Try a short straight search before a panorama. Exclusions need a mapped scan first."""
        sight = self._eyes.sight
        if (
            (self.floor and self.floor.excluded)
            or not sight
            or not self.room_to_approach(self._clock())
            or sight.free[0] <= STOP_AT + SCOUT
        ):
            return
        self.thought = "Searching the open floor ahead."
        yield from self._drive(SCOUT / SPEED, straight=True)

    def _gesture(self, steps: Steps) -> Iterator[Move]:
        def room() -> bool:
            return self.room_to_approach(self._clock())

        for button, seconds in perform(steps, self._turn_speed * self._faster, room):
            until = self._clock() + seconds
            while self._clock() < until:
                now = self._clock()
                if (
                    not self.fresh_depth(now)
                    or self._someone(self._looked_until) is not None
                    or (button is FORWARD and not room())
                ):
                    return
                yield button, min(0.05, until - now)
                if button is FORWARD:
                    self.drove(self._clock() - now, self._heading.degrees)

    def _check_people(self) -> Iterator[Move]:
        """Resolve a pending sighting before committing to another route."""
        if self._found is not None:
            return
        self._found = self._recognise()
        while self._asking:
            yield None, 0.05
            self._found = self._recognise()

    def _reacquire(self, someone: float) -> Generator[Move, None, bool]:
        until = self._clock() + FINDER_NEEDS
        while self._clock() < until:
            seen = self._someone(self._looked_until)
            if seen is not None and apart(seen, someone) < VIEW / 2:
                return True
            yield None, 0.05
        return False

    def _go_after(self, someone: float) -> Generator[Move, None, bool]:
        """Turn to someone. True if they are in sight, so that the chase can begin."""
        self._found = None
        self._rounds += 1
        if self._rounds > ROUNDS:
            self._leave_alone(someone)
            return False
        seen = self._someone(self._clock() - TOO_OLD)
        if seen is not None and apart(seen, someone) < VIEW / 2:
            return True
        yield from self._turn_to(someone)
        self._looked_until = self._clock()
        yield from self._settle()
        return (yield from self._reacquire(someone))

    def _go_round(self, goal: Spot, looks: bool = False) -> Generator[Move, None, tuple[float, str]]:
        """Drive a bit past what's in between, always on the same side, and face the goal again."""
        towards = self._towards(goal)
        result = (0.0, "no clear detour")
        for side, look in ((self._side, 0), (self._side, 60), (-self._side, 0), (-self._side, 60)):
            yield from self._turn_to(towards + side * look)
            yield from self._settle()
            sight = self._eyes.sight
            ways = (
                [
                    turn
                    for turn, metres in sight.free.items()
                    if metres > WORTH_IT and side * turn + look >= 10
                ]
                if sight
                else []
            )
            if ways:
                self._side = side
                yield from self._turn_to(self._heading.degrees + min(ways, key=lambda turn: side * turn))
                yield from self._settle()
                result = yield from self._drive(ROUND, looks)
                break
        if self._found is not None:
            return result
        yield from self._turn_to(self._towards(goal))
        if not looks:
            self._looked_until = self._clock()
        yield from self._settle()
        return result

    def _towards(self, place: tuple[float, float]) -> float:
        return math.degrees(math.atan2(place[0] - self._x, place[1] - self._y))

    def _go_somewhere(self) -> Generator[Move, None, None]:
        self.thought = "Patrolling. Scanning this room for you and checking exits."
        began = self._clock()
        views = yield from self._look_around()
        if not views:
            return  # someone is there
        pose = self.floor.locate(began, self._clock()) if self.floor else None
        here = Place(self._x, self._y, self._heading.degrees)
        ways = yield from self._ways(here, views)
        yield from self._check_people()
        if self._found is not None:
            return
        at = [round(here.x, 1), round(here.y, 1)]
        preferred = None
        if self.floor:
            if not self.floor.active:
                pose = None
            self.search.map_links = {
                pair
                for pair, pt in self.floor.doors.items()
                if self.floor.active and not self.floor.blocked(pt, pt)
            }
            if pose:
                self.search.align(pose[0])
                ways = [w for w in ways if self.floor.allowed(pose, w, here)]
            guide = self.floor.guide(pose, set(self.search.labels.values()), ways) if pose else None
            if guide:
                preferred = guide[1]
            self._log.add(
                "floor guidance",
                room=pose[0] if pose else None,
                toward=guide[0] if guide else None,
                links=len(self.search.map_links) // 2,
                seen=self.floor.seen,
            )  # [seconds, room, map yaw, own heading]
        way = self.search.plan(ways, here, BEYOND, preferred, self._predicted_bearing())
        self._prediction = None
        self._log.add(
            "patrol route",
            options=len(ways),
            doors=sum(w.goal is not None for w in ways),
            reason=self.search.reason,
        )
        ways = [way] if way else []
        schema = {"see": {"type": "string"}, "room": {"enum": ROOMS}}
        if self.search.names:
            schema["room"] = {"enum": list(dict.fromkeys([*self.search.names.values(), "other"]))}
        # Naming the room doesn't change the way, so it speaks and turns towards it meanwhile.
        # The room is written down before it drives, which may take it into another one.
        stopped_at = self._clock()
        known_room = self.search.labels.get(self.search.room)
        thinking = None
        if not pose and known_room is None:
            thinking = self._mind.ask(self._question(), schema, [_sheet(views)])
        # A completed scan is a natural pause, including when a route is available.
        yield from self._remark(SEARCH)
        if way and self._found is None:
            yield from self._watch_turn(self._towards(way.goal) if way.goal else way.heading, settle=False)
        if self._found is not None:
            if thinking is not None:
                thinking.cancel()
            return
        answer = (yield from self._think(thinking, stopped_at)) if thinking is not None else None
        if self._found is not None:
            return
        if pose and self.floor and not self.floor.active:
            self.search.choice = None
            yield None, 0.1
            return
        if pose and self.floor and self.floor.active:
            self.saw = self.search.names[pose[0]]
            self.search.scan(self.search.names[pose[0]], confirmed=pose[0])
        elif known_room is not None:
            self.saw = f"Estimated room: {self.search.names[known_room]}"
            self.search.scan(self.search.names[known_room])
        else:
            if not answer:
                self.saw = ""
            self.search.scan(answer["room"] if answer else "")
        self.search.save(self._log, at)
        if self.search.done:
            # Keep the graph and blocked exits, but count coverage afresh.
            stalled = bool(self.search.remaining) or not self.search.names
            self.search.labels.clear()
            self.search.scanned.clear()
            self._checked_doors.clear()
            self.search.idle = 0
            self.search.done = ""
            self.thought = "Looking again for people."
            if stalled:
                # Rest between unsuccessful passes, but react to a new sighting.
                until = stopped_at + 10
                while (
                    self._found is None
                    and self._clock() < until
                    and self._someone(self._looked_until) is None
                ):
                    yield None, 0.1
                return
        if answer:
            self.thought = answer["see"]
            self.saw = f"{answer['room']}: {answer['see']}"
            if self.search.names:
                self.saw = (
                    f"Estimated {len(self.search.labels)}/{len(self.search.names)} scanned. " + self.saw
                )
            if answer["room"] != "other" and (not self._rooms or answer["room"] != self._rooms[-1]):
                self._rooms.append(answer["room"])
        self._log.add("thought", at=at, ways=[str(way) for way in ways], **(answer or {}))
        if way is None:
            self._blocked.clear()
            self._did.append("found no way on")
            yield from self._gesture(self.manner().search)
            yield None, 0.1
            return
        self._side_doors = [(d.at, d.behind) for d in self._doors]
        if pose and self.floor and self.floor.active:
            for room, bearing, metres in self.floor.nearby_doors(pose):
                self._side_doors.append((_ahead(here, bearing, metres), self.floor.names[room]))
        if way.goal:
            entrance = _ahead(here, way.heading, math.dist(here[:2], way.goal) - BEYOND)
            self._side_doors = [(at, name) for at, name in self._side_doors if math.dist(at, entrance) > BEEN]
        self._going_to = (
            way.goal or _ahead(here, way.heading, min(way.metres, GOAL_AT_MOST)),
            way.behind or "open floor",
        )
        if way.goal:
            self.thought = f"{self.search.reason.capitalize()} via {way.behind}"
            metres, why = yield from self._go_through(way.goal)
            self.search.finish(why == "went through it", self._found is not None)
            self.search.save(self._log, [round(self._x, 1), round(self._y, 1)])
        else:
            self.thought = "Patrolling open floor for a better view."
            yield from self._watch_turn(way.heading)
            if self._found is not None:
                metres, why = 0.0, "then saw a person"
            else:
                metres, why = yield from self._drive(min(LONGEST_DRIVE, way.metres / SPEED))
            self.search.finish(metres >= NOWHERE, self._found is not None)
        self._going_to = None
        self._side_doors.clear()
        if metres < NOWHERE and self._found is None:
            self._blocked.append(Place(here.x, here.y, way.heading))
        self._did.append(f"drove {metres:.1f} m towards {way.behind or 'open floor'}, {why}")

    def _go_through(self, goal: tuple[float, float]) -> Generator[Move, None, tuple[float, str]]:
        """Drive to a place behind a doorway, also past what's in the way."""
        metres = 0.0
        why = ""
        previous = math.inf
        for attempt in range(TRIES):
            yield from self._watch_turn(self._towards(goal))
            if self._found is not None:
                why = "then saw a person"
                break
            far = math.dist(goal, (self._x, self._y))
            if far >= THERE:
                driven, why = yield from self._drive(far / SPEED)
                metres += driven
                if self._found is not None or "stuck" in why:
                    break
            remaining = math.dist(goal, (self._x, self._y))
            if remaining < THERE:
                why = "went through it"
                self._goals.append(goal)
                break
            if previous - remaining < MIN_PROGRESS or attempt == TRIES - 1:
                why = "no progress towards doorway" if attempt < TRIES - 1 else "doorway retry limit"
                self._blocked.append(Place(self._x, self._y, self._towards(goal)))
                break
            previous = remaining
            detour, why = yield from self._go_round(goal, looks=True)
            metres += detour
            if self._found is not None:
                break
            if "stuck" in why or detour == 0:
                self._blocked.append(Place(self._x, self._y, self._towards(goal)))
                break
        self._log.add("doorway", metres=round(metres, 1), why=why)
        return metres, why

    def _look_around(self) -> Generator[Move, None, list[View]]:
        """Turn once all the way round. Returns what it saw in each direction, or nothing if someone is there."""
        yield from self._settle()
        began = self._clock()
        assert self._eyes.sight
        first, start, seen = strip(self._eyes.sight.frame), self._heading.degrees, self._eyes.sight.taken
        views: list[View] = []
        likeness = 0.0
        while True:
            sight = self._eyes.sight
            if sight is None or not 0 <= self._clock() - sight.taken < TOO_OLD:
                yield None, 0.05
                continue
            if sight.taken > seen or not views:
                seen = sight.taken
                heading = self._heading.at(sight.taken - PICTURE_DELAY)
                counted = heading - start
                if len(views) < PICTURES and counted >= 360 / PICTURES * len(views):
                    # _ways cannot choose a route here without a clear depth ray.
                    # Still keep the image for room context and check people on every frame.
                    question = None
                    here = Place(self._x, self._y, heading)
                    if any(WORTH_IT < m <= FARTHEST and not self._was_blocked(here, heading + turn)
                           for turn, m in sight.free.items()):
                        question = self._mind.ask(WAYS_OUT, WAYS_ANSWER, [jpeg(sight.frame)])
                    views.append(View(sight, heading, question))
                if len(views) == PICTURES and self._asking is None:
                    left, likeness = still_to_turn(first, strip(sight.frame))
                    if likeness > SAME_PICTURE and abs(left) < 15:
                        views = self._correct(views, start, counted, 360 - left)
                        break
                    if counted > ROUND_AT_MOST:
                        break
            self._found = self._recognise()
            if self._found is not None:
                for view in views:
                    if view.ways_out is not None:
                        view.ways_out.cancel()
                return []
            yield (None if self._asking else RIGHT), 0.05
        self._log.add(
            "looked around",
            doorway_queries=sum(view.ways_out is not None for view in views),
            seconds=round(self._clock() - began, 1),
            counted=round(counted),
            likeness=round(likeness, 2),
            faster=round(self._faster, 3),
        )
        return views

    def _correct(self, views: list[View], start: float, counted: float, really: float) -> list[View]:
        """It has turned further than counted, or less far. Put its headings right and learn from it."""
        ratio = really / counted
        self._heading.shift(really - counted)
        self._faster *= ratio
        return [view._replace(heading=start + (view.heading - start) * ratio) for view in views]

    def _ways(self, here: Place, views: list[View]) -> Generator[Move, None, list[Way]]:
        """The ways it can go: new ways out if there are any, otherwise new open floor, otherwise all it knows."""
        found: list[Way] = []
        self._doors = []
        until = self._clock() + SEARCHES_AT_MOST
        for name, view in zip(PLACES, views, strict=True):
            free = {
                turn: metres
                for turn, metres in view.sight.free.items()
                if WORTH_IT < metres <= FARTHEST and not self._was_blocked(here, view.heading + turn)
            }
            answer = None
            if view.ways_out is not None and not free:
                view.ways_out.cancel()
            elif view.ways_out is not None:
                answer = yield from self._wait_for(view.ways_out, until)
            if self._found is not None:
                for pending in views:
                    if pending.ways_out is not None:
                        pending.ways_out.cancel()
                return []
            exits = answer.get("ways") if answer else None
            for way in exits[:3] if isinstance(exits, list) else []:
                if not isinstance(way, dict) or not isinstance(way.get("behind"), str):
                    continue
                box = way.get("box")
                if not isinstance(box, list) or len(box) != 4 or any(type(n) is not int for n in box):
                    continue
                left, top, right, bottom = box
                behind = " ".join(way["behind"].split())[:64]
                if (
                    not 0 <= left < right <= 1000
                    or not 0 <= top < bottom
                    or right - left >= 600
                    or not 400 < bottom <= 1000
                    or NOT_AN_EXIT.search(behind)
                ):
                    continue
                wanted = aside((left + right) / 1000 - 1)
                near = min(free, key=lambda turn: abs(turn - wanted), default=None)
                if (near is None or abs(near - wanted) >= NEXT_TO
                        or self._was_blocked(here, view.heading + wanted)):
                    continue
                to_door = opening(view.sight.ahead, left / 1000, right / 1000)
                metres = to_door + BEYOND
                half = math.radians(aside(2 * right / 1000 - 1) - aside(2 * left / 1000 - 1)) / 2
                self._doors.append(
                    Door(
                        _ahead(here, view.heading + wanted, to_door),
                        behind or "somewhere",
                        2 * to_door * math.tan(half),
                        here[:2],
                    )
                )
                found.append(self._way_out(here, view.heading + wanted, metres, free[near], behind, name))
            if free:
                farthest = max(
                    free, key=lambda turn: self._way(here, view, turn, free[turn], "", name).sort_key()
                )
                found.append(self._way(here, view, farthest, free[farthest], "", name))
        ways: list[Way] = []
        for new in sorted(found, key=lambda w: (w.goal is not None, w.sort_key()), reverse=True):
            if all(apart(way.heading, new.heading) > NEXT_TO for way in ways):
                ways.append(new)
        return ways

    def _way_out(
        self, here: Place, heading: float, metres: float, free: float, behind: str, picture: str
    ) -> Way:
        turn = math.radians(heading)
        goal = here.x + metres * math.sin(turn), here.y + metres * math.cos(turn)
        known = any(math.dist(goal, place) < BEEN for place in (*self._path, *self._goals))
        return Way(heading, free, behind or "somewhere", picture, known, goal)

    def _way(self, here: Place, view: View, turn: int, metres: float, behind: str, picture: str) -> Way:
        heading = view.heading + turn
        return Way(heading, metres, behind, picture, self._been(here, heading, min(metres, 1.5)))

    def _was_blocked(self, here: Place, heading: float) -> bool:
        return any(
            math.dist(b[:2], here[:2]) < BEEN / 2 and apart(b.heading, heading) < 25 for b in self._blocked
        )

    def _been(self, here: Place, heading: float, metres: float) -> bool:
        x = here.x + metres * math.sin(math.radians(heading))
        y = here.y + metres * math.cos(math.radians(heading))
        return any(math.dist(place, (x, y)) < BEEN for place in self._path[:-1])

    def _question(self) -> str:
        return (
            "Six floor-level photos show one rotation, left to right. Identify the current room, "
            "not a room beyond a doorway. Use other if unsure. "
            f"Recent rooms: {', '.join(self._rooms) or 'none'}. "
            f"Recent moves: {', '.join(self._did)}. "
            "Answer with see: surroundings in at most 15 words. room: current room."
        )

    def _recognise(self) -> float | None:
        """Check a candidate, giving a persistent detection a second view before rejecting it."""
        check = self._asking
        now = self._clock()
        if check is None or check.answer is None:
            person = self._sees.person
            someone = self._person_heading(person, self._looked_until)
            if someone is None:
                if check and now - check.since >= FINDER_NEEDS:
                    self._asking = None
                return None
            self._looked_until = person.taken
            retry = check is not None and apart(someone, check.heading) <= SAME_TARGET
            if retry:
                position = "left" if person.x < -0.33 else "right" if person.x > 0.33 else "middle"
                question = CHECK_AGAIN.format(position=position)
                picture = jpeg(person.frame)
            else:
                question = IS_IT_A_PERSON
                picture = _close_up(person)
            asked = self._mind.ask(question, {"person": {"type": "boolean"}}, [picture], urgent=True)
            weak = check.require_both if retry else person.score < PERSON_SCORE and person.width >= 0.22
            self._asking = PersonCheck(someone, now, asked, retry, weak, retry and check.first_positive)
            return None
        answer = check.answer
        if not answer.done():
            if now - check.since > THINKS_AT_MOST:
                answer.cancel()
                self._asking = None
                self._check_failures += 1
            return None
        self._asking = None
        result = None if answer.cancelled() or answer.exception() else answer.result()
        if not isinstance(result, dict) or type(result.get("person")) is not bool:
            self._log.add("person check failed")
            self._check_failures += 1
            return None
        self._check_failures = 0
        confirmed = result["person"]
        self._log.add(
            "is it a person",
            person=confirmed,
            heading=round(check.heading),
            retry=check.retry,
            after=round(now - check.since, 1),
            frame_age=round(now - self._looked_until, 2),
        )
        if confirmed and (not check.require_both or check.first_positive):
            return check.heading
        if check.retry:
            self._leave_alone(check.heading)
        else:
            self._asking = PersonCheck(check.heading, now, None, True, check.require_both, confirmed)
        return None

    def _leave_alone(self, heading: float, prolonged: bool = False) -> None:
        now = self._clock()
        here = Place(self._x, self._y, heading)
        self._no_person = [entry for entry in self._no_person if now - entry[1] < REPEAT_WINDOW]
        repeat = any(math.dist(at[:2], here[:2]) < BEEN and apart(at.heading, heading) < 25
                     for at, _, _ in self._no_person)
        delay = RECHECK_AFTER if repeat or prolonged else NOT_A_PERSON_FOR
        self._no_person.append((here, now, now + delay))

    def _someone(self, since: float) -> float | None:
        """The heading of someone the finder has seen, unless the brain knows better."""
        return self._person_heading(self._sees.person, since)

    def _person_heading(self, person: Any, since: float) -> float | None:
        if (
            not person
            or person.taken <= since
            or not person.likely
            or not 0 <= self._clock() - person.taken < TOO_OLD
        ):
            return None
        heading = self._heading.in_picture(person.x, person.taken)
        return None if self._leaves_alone(heading) else heading

    def ignored(self, person: Any) -> bool:
        return bool(self._no_person and self._leaves_alone(self._heading.in_picture(person.x, person.taken)))

    def _leaves_alone(self, heading: float) -> str:
        """Why it doesn't go after someone there, or nothing if it does."""
        now = self._clock()
        ignored = any(
            now < until and math.dist(at[:2], (self._x, self._y)) < BEEN
            and apart(heading, at.heading) <= (25 if until - checked > NOT_A_PERSON_FOR else SAME_TARGET)
            for at, checked, until in self._no_person
        )
        return "skipping repeat" if ignored else ""

    def marks(self, taken: float) -> list[Mark]:
        """What the brain sees, where it is in the picture that came in at this time."""
        facing = self._heading.at(taken - PICTURE_DELAY)
        here = self._x, self._y
        marks = []
        shown = [
            (door.at, door.width, DOOR_HEIGHT, f"way out: {door.behind}", "doorway")
            for door in self._doors
            if math.dist(door.seen_from, here) < SHOWN_FROM
        ]
        if self._going_to:
            shown.append((self._going_to[0], *GOAL_SIZE, f"going to: {self._going_to[1]}", "goal"))
        for at, width, height, text, kind in shown:
            far = max(math.dist(at, here), 0.2)
            half = math.degrees(math.atan(width / 2 / far))
            high = (
                2 * math.tan(math.radians(VIEW / 2)) * 9 / 16 * far
            )  # metres the picture shows from top to bottom
            top, bottom = 0.5 - (height - CAMERA_HEIGHT) / high, 0.5 + CAMERA_HEIGHT / high
            marks += _mark(self._towards(at) - facing, half, top, bottom, text, kind)
        person = self._sees.person
        if person and person.likely and 0 <= taken - person.taken < SHOWN_FOR:
            heading = self._heading.in_picture(person.x, person.taken)
            alone = "" if self.chasing else self._leaves_alone(heading)
            sure = self.chasing or (self._found is not None and apart(self._found, heading) < NEXT_TO)
            checking = "checking again" if self._asking and self._asking.retry else "a person? checking"
            text = alone or ("person!" if sure else checking)
            half = person.width * VIEW / 2
            marks += _mark(heading - facing, half, 0.0, person.bottom, text, "nobody" if alone else "person")
        return marks

    def _settle(self) -> Iterator[Move]:
        """Stand until there's a picture from after it stopped."""
        began = self._clock()
        while not self._eyes.sight or self._eyes.sight.taken < began + PICTURE_DELAY + SETTLES:
            yield None, 0.05

    def _think(
        self, thinking: "Future[dict[str, Any]]", asked_at: float
    ) -> Generator[Move, None, dict[str, Any] | None]:
        """The answer to a question asked earlier. Logs how long it stood waiting for it after the rest."""
        began = self._clock()
        result = yield from self._wait_for(thinking, began + ROOM_WAIT)
        rooms = self.search.names.values() if self.search.names else ROOMS
        if result and isinstance(result.get("see"), str) and result.get("room") in (*rooms, "other"):
            self._log.add(
                "thinking took",
                seconds=round(self._clock() - asked_at, 2),
                waited=round(self._clock() - began, 2),
            )
            return {"room": result["room"], "see": " ".join(result["see"].split())[:160]}
        return None

    def _wait_for(
        self, thinking: "Future[dict[str, Any]]", until: float
    ) -> Generator[Move, None, dict[str, Any] | None]:
        while not thinking.done():
            yield from self._check_people()
            if self._found is not None:
                thinking.cancel()
                return None
            if self._clock() > until:
                thinking.cancel()
                self._log.add("no answer")
                return None
            yield None, 0.05
        try:
            result: dict[str, Any] = thinking.result()
        except Exception as error:
            self._log.add("no answer", kind=type(error).__name__)
            return None
        return result if isinstance(result, dict) else None

    def _turn_to(self, target: float) -> Iterator[Move]:
        left = (target - self._heading.degrees + 180) % 360 - 180
        if abs(left) > TURN_TO:
            yield RIGHT if left > 0 else LEFT, abs(left) / (self._turn_speed * self._faster) + STARTS_LATE

    def _side_door(self) -> tuple[Spot, str] | None:
        for at, name in self._side_doors:
            distance = math.dist(at, (self._x, self._y))
            if (
                0.25 <= distance <= PEEK_RANGE
                and 55 <= apart(self._towards(at), self.heading_degrees) <= 110
                and all(math.dist(at, old) > BEEN for old in self._checked_doors)
            ):
                return at, name
        return None

    def _watch_turn(self, target: float, *, settle: bool = True) -> Iterator[Move]:
        """Check depth and people throughout the turn, including route selection."""
        while self._found is None:
            move = next(self._turn_to(target), None)
            if not move:
                break
            button, seconds = move
            until = self._clock() + seconds
            while self._clock() < until:
                self._found = self._recognise()
                if self._found is not None:
                    return
                if self._asking or not self.fresh_depth(self._clock()):
                    yield from self._check_people()
                    if self._found is not None:
                        return
                    yield from self._settle()
                    break  # recalculate the remaining angle after a stop
                yield button, min(0.05, until - self._clock())
            else:
                break
        if settle:
            yield from self._settle()
            yield from self._check_people()

    def _look_in(self, at: Spot, name: str) -> Iterator[Move]:
        resume, route = self.heading_degrees, self.thought
        self.thought = f"Checking the side doorway to {name}."
        yield from self._settle()
        yield from self._check_people()
        if self._found is not None:
            return
        yield from self._watch_turn(self._towards(at))
        if self._found is not None:
            return
        self._checked_doors.append(at)
        until = self._clock() + PEEK_SECONDS
        while self._clock() < until:
            yield from self._check_people()
            if self._found is not None:
                break
            yield None, 0.05
        if self._found is None:
            yield from self._check_people()
        self._log.add("looked in", doorway=name, found=self._found is not None)
        if self._found is None:
            yield from self._watch_turn(resume)
            self.thought = route

    def _drive(
        self, longest: float = LONGEST_DRIVE, looks: bool = True, *, straight: bool = False
    ) -> Generator[Move, None, tuple[float, str]]:
        """Drive on until there's no way on. Returns how far it got, and what ended it."""
        until = self._clock() + longest
        moving_since: float | None = None
        wanted = self._heading.degrees
        detours = 0
        metres = 0.0
        why = "still free ahead"
        sight = self._eyes.sight
        while self._clock() < until:
            now = self._clock()
            sight = self._eyes.sight
            if looks:
                self._found = self._recognise()
                if self._found is not None:
                    why = "then saw a person"
                    break
                if self._asking:
                    moving_since = None
                    yield None, 0.05
                    continue
            if straight and not self.room_to_approach(now):
                why = "no longer clear ahead"
                break
            if not self.fresh_depth(now):
                moving_since = None
                yield None, 0.05
                continue
            if looks and not straight and (door := self._side_door()):
                moving_since = None
                yield from self._look_in(*door)
                if self._found is not None:
                    why = "then saw a person"
                    break
                until += self._clock() - now  # a stationary look uses no travel distance
                continue
            if not self.clear_ahead(now):
                around = self._way_around(wanted) if detours < DETOURS else None
                if around is None:
                    why = "then something was in the way"
                    break
                detours += 1
                moving_since = None
                target = self._heading.degrees + around
                if looks:
                    yield from self._watch_turn(target)
                    if self._found is not None:
                        why = "then saw a person"
                        break
                else:
                    yield from self._turn_to(target)
                    yield from self._settle()
                continue
            if moving_since is None:
                moving_since = now
            if self.stalled(now, moving_since):
                why = "but got stuck on something there"
                self._blocked.append(Place(self._x, self._y, self._heading.degrees))
                break
            yield FORWARD, 0.05
            step = self._clock() - now
            metres += SPEED * step
            self.drove(step, self._heading.degrees)
        if looks and self._asking:
            yield from self._check_people()
            if self._found is not None:
                why = "then saw a person"
        self._log.add(
            "drove", metres=round(metres, 1), why=why, detours=detours, change=sight and sight.change
        )
        return metres, why

    def _way_around(self, wanted: float) -> int | None:
        """A free way past what's in front, not too far from where it was going."""
        sight = self._eyes.sight
        off = self._heading.degrees - wanted
        free = (
            {turn: metres for turn, metres in sight.free.items() if abs(off + turn) <= DETOUR}
            if sight
            else {}
        )
        ways = [turn for turn, metres in free.items() if metres > WORTH_IT and abs(turn) >= 10]
        return min(ways, key=abs, default=None)


def _ahead(start: Place, heading: float, metres: float) -> Spot:
    turn = math.radians(heading)
    return start.x + metres * math.sin(turn), start.y + metres * math.cos(turn)


def _mark(turn: float, half: float, top: float, bottom: float, text: str, kind: str) -> list[Mark]:
    """The box for something that many degrees aside and half as wide, or nothing if it's out of the picture."""
    turn = (turn + 180) % 360 - 180
    if abs(turn) - half > VIEW / 2 or abs(turn) > 80:
        return []
    left, right = across(max(turn - half, -80.0)), across(min(turn + half, 80.0))
    return [Mark(_inside(left), _inside(top), _inside(right), _inside(bottom), text, kind)]


def _inside(edge: float) -> float:
    return round(min(max(edge, 0.0), 1.0), 3)


def _close_up(person: Any) -> bytes:
    """The part of the picture someone is in, with some room beside them."""
    picture = person.frame.reformat(format="rgb24").to_ndarray()
    width = picture.shape[1]
    half = max(0.25, person.width) * width
    middle = min(max((person.x + 1) / 2 * width, half), width - half) if half < width / 2 else width / 2
    part = picture[:, max(0, int(middle - half)) : int(middle + half)]
    across = round(part.shape[1] * PICTURE_SIZE[1] / part.shape[0] / 2) * 2
    return jpeg(
        av.VideoFrame.from_ndarray(np.ascontiguousarray(part), format="rgb24"), (across, PICTURE_SIZE[1])
    )


def _sheet(views: list[View]) -> bytes:
    pictures = [view.sight.frame.reformat(*SMALL, format="rgb24").to_ndarray() for view in views]
    for picture in pictures:
        picture[:3] = picture[-3:] = picture[:, :3] = picture[:, -3:] = 0
    sheet = np.vstack([np.hstack(pictures[:3]), np.hstack(pictures[3:])])
    return jpeg(av.VideoFrame.from_ndarray(sheet, format="rgb24"), (sheet.shape[1], sheet.shape[0]))
