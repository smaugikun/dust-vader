"""Chasing a person the robot's camera sees, on a hunt.

Finder looks for people in the picture, here on the PC, and keeps no pictures.
Follower decides the next move from what was seen. The picture comes late, so it
keeps count of how far the robot has turned since. The brain drives until it has
decided to chase someone; keeping them in sight is then done here, because
thinking is too slow for that.
"""

import math
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import NamedTuple, Protocol

import av
import numpy as np

from brain import PERSON_SCORE, Brain, Mark
from camera import Camera
from hunt_lines import CAUGHT, SPOTTED
from manners import CLOSE, perform
from robot import FORWARD, LEFT, RIGHT, Button, Log
from steering import CAMERA_HEIGHT, PICTURE_DELAY, TURN_FROM, TURN_TO, VIEW, Heading, apart
from vision_gpu import VisionModel

MODEL = Path(__file__).with_name("yolox_s.onnx")
MODEL_SIZE = 640
SURE = PERSON_SCORE
POSSIBLE = 0.24  # weaker detections count if they repeat in the same place
MATCH_WITHIN = 0.35  # seconds between matching pictures
VERY_SURE = 0.7  # then its size doesn't matter
WIDEST = 1.0  # metres; anything wider is a sofa or a curtain

TOO_OLD = 0.5  # seconds without seeing anyone before it stops driving
FINISH_TURN = 1.2  # seconds it may still turn to where someone was last seen
REMEMBER_TARGET = 3.0  # seconds to retain a confirmed track, even while stopped
STATIC_LIMIT = 18.0  # allow time for a stationary greeting, then resume patrol
WEAK_STATIC_LIMIT = 6.0

FINAL_STEP = 0.25  # nominally 6 cm, once per chase
POUNCE_SECONDS = 0.6  # one short show of enthusiasm at ordinary speed
POUNCE_WIDTH = 0.17  # only when the person still looks distant
CAUGHT_AFTER = 1.0  # seconds close to someone
NO_NEARER = 2.0  # seconds a chase may go on without driving nearer


class Person(NamedTuple):
    x: float  # middle of the person: -1 is the left edge of the picture, 1 the right
    width: float  # of the picture's width
    bottom: float  # 1 is the lower edge of the picture
    score: float
    taken: float
    likely: bool = True  # of a person's size, or beyond doubt
    frame: av.VideoFrame | None = None  # they were seen in


class Sees(Protocol):
    person: Person | None
    failed: bool

    @property
    def ready(self) -> bool: ...

    def start(self, hunt: Brain) -> None: ...

    def stop(self) -> None: ...


class Finder:
    @staticmethod
    def is_set_up() -> bool:
        return MODEL.exists()

    def __init__(self, camera: Camera, log: Log) -> None:
        self._person: Person | None = None
        self._candidates: list[Person] = []
        self._hunt: Brain | None = None
        self._camera = camera
        self._log = log
        self.model = VisionModel(MODEL, (MODEL_SIZE, MODEL_SIZE))
        self.failed = False
        self._stopping = threading.Event()
        self._lock = threading.Lock()

    @property
    def person(self) -> Person | None:
        # Select on the driving thread, where heading history and rejections live.
        # A rejected chair must not hide a second candidate in the same picture.
        candidates, hunt = self._candidates, self._hunt
        if not hunt:
            return None
        before = self._person
        if not hunt.chasing:
            if before and hunt.ignored(before):
                before = None
            candidates = [p for p in candidates if not hunt.ignored(p)]
        self._person = choose(candidates, before, chasing=hunt.chasing)
        return self._person

    @property
    def ready(self) -> bool:
        """Whether pictures are coming in."""
        return self._camera.age() < 2

    def start(self, hunt: Brain) -> None:
        self.stop()
        self._person = None
        self._candidates = []
        self._hunt = hunt
        self._stopping = threading.Event()
        threading.Thread(target=self._look, args=(self._stopping,), daemon=True).start()

    def stop(self) -> None:
        with self._lock:
            self._stopping.set()
            self._hunt = None
            self._person = None
            self._candidates = []

    def _look(self, stopping: threading.Event) -> None:
        previous: list[Person] = []
        for frame, taken in self._camera.frames(stopping, self._log, "people"):
            try:
                people = find_people(self.model, frame, taken, POSSIBLE)
                candidates = repeated_detections(people, previous)
            except Exception as error:
                self._log.add("GPU inference failed", model="people", why=repr(error))
                self.failed = True
                return
            if people:
                previous = people
            with self._lock:
                if stopping.is_set():
                    return
                self._candidates = candidates


def find_people(
    model: VisionModel, frame: av.VideoFrame, taken: float, minimum: float = SURE
) -> list[Person]:
    scale = MODEL_SIZE / max(frame.width, frame.height)
    width, height = round(frame.width * scale), round(frame.height * scale)
    picture = np.full((MODEL_SIZE, MODEL_SIZE, 3), 114, np.float32)
    picture[:height, :width] = frame.reformat(width, height, format="bgr24").to_ndarray()
    found = model.infer(picture.transpose(2, 0, 1)[None])
    if found.shape != (len(_CELLS), 85):
        raise ValueError("Unexpected YOLOX output")

    score = found[:, 4] * found[:, 5]  # that something is there, and that it's a person
    # YOLOX predicts all COCO classes per anchor. A stronger chair or other
    # object prediction used to be discarded before checking the person score.
    sure = np.flatnonzero(score > minimum)
    if not sure.size:
        return []
    sure = sure[found[sure, 5] > found[sure, 6:].max(axis=1)]
    middle = (found[sure, :2] + _CELLS[sure]) * _STEPS[sure]
    with np.errstate(over="ignore"):
        size = np.exp(found[sure, 2:4]) * _STEPS[sure]
    people = []
    for (x, y), (w, h), s in zip(middle, size, score[sure], strict=True):
        if not (0 <= x < width and 0 <= y < height and 0 < w <= 2 * width and 0 < h <= 2 * height):
            continue  # letterbox padding or an invalid box
        bottom = y + h / 2
        likely = s > VERY_SURE or metres_wide(w, bottom - height / 2) < WIDEST
        x, w, bottom = float(2 * x / width - 1), float(w / width), float(bottom / height)
        people.append(Person(x, w, bottom, float(s), taken, likely, frame))
    return people


def metres_wide(width: float, below_middle: float) -> float:
    """How wide something is that stands on the floor. The camera looks straight ahead."""
    return width * CAMERA_HEIGHT / below_middle if below_middle > 0 else math.inf


def repeated_detections(people: list[Person], previous: list[Person]) -> list[Person]:
    """Keep strong detections and corroborate weak ones across distinct camera frames."""

    def matches(p: Person, old: Person) -> bool:
        return (
            old.likely
            and 0 < p.taken - old.taken <= MATCH_WITHIN
            and abs(p.x - old.x) < 0.18
            and abs(p.bottom - old.bottom) < 0.12
            and 0.65 * old.width <= p.width <= 1.55 * old.width
        )

    return [p for p in people if p.score > SURE or any(matches(p, old) for old in previous)]


def choose(people: list[Person], before: Person | None, *, chasing: bool = False) -> Person | None:
    """Stay with the person chased so far, otherwise take the nearest one."""
    people = [p for p in people if p.likely]
    if not people:
        return before
    if before and (chasing or people[0].taken - before.taken < 1.5):
        # Prefer a continuous track. Wait out brief occlusions before switching.
        candidates = [
            p
            for p in people
            if abs(p.x - before.x) <= 0.55 and 0.45 * before.width <= p.width <= 2.2 * before.width
        ]
        if not candidates:
            return before
        return min(
            candidates, key=lambda p: abs(p.x - before.x) + 0.3 * abs(math.log(p.width / before.width))
        )
    return max(people, key=lambda p: (p.score > SURE, p.width))


def _cells() -> tuple[np.ndarray, np.ndarray]:
    """Where in the picture each of the model's answers belongs."""
    cells, steps = [], []
    for step in (8, 16, 32):
        count = MODEL_SIZE // step
        y, x = np.mgrid[:count, :count]
        cells.append(np.stack((x, y), 2).reshape(-1, 2))
        steps.append(np.full((count * count, 1), step))
    return np.concatenate(cells), np.concatenate(steps)


_CELLS, _STEPS = _cells()


class Follower:
    def __init__(self, sees: Sees, log: Log, brain: Brain) -> None:
        self.message = ""
        self.gave_up = ""  # why
        self.brain = brain
        self._sees = sees
        self._log = log
        self.pounce = False
        self._logged = ("", 0.0)
        self._begin(0.0)

    def _begin(self, now: float) -> None:
        self._now = now
        self._elapsed = 0.0
        self._began = now
        self._heading = Heading()
        self._target = 0.0  # the heading at which the person is straight ahead
        self._anchor: tuple[float, float, float] | None = None
        self._confidence = 0.0
        self._holding_since: float | None = None
        self._drift = 0.0
        self._half_person = 0.0  # degrees from the person's middle to their side
        self._newest = 0.0
        self._turning: Button | None = None
        self._going = False
        self._close_since = 0.0
        self._caught = False
        self._reacted = False
        self._met_close = False
        self._step_used = False
        self._approach_until = 0.0
        self._nearer = now  # when it last drove towards the person, or was close
        self._driving_since: float | None = None
        self._moves: Iterator[tuple[Button | None, float]] | None = None
        self._step: Button | None = None
        self._step_until = 0.0
        self._gesture: Iterator[tuple[Button | None, float]] | None = None
        self._gesture_until = 0.0
        self._rest_until = 0.0
        self._close = CLOSE
        self._poised_since = 0.0
        self._pounce_until: float | None = None  # None before a feint, zero once cancelled or spent

    def start(self, now: float) -> None:
        self.message = "Looking for you."
        self.gave_up = ""
        self._begin(now)
        self.brain.start()
        self._sees.start(self.brain)

    def stop(self) -> None:
        self._sees.stop()
        self.brain.stop()

    @property
    def ready(self) -> bool:
        return self._sees.ready

    @property
    def vision_failed(self) -> bool:
        return self._sees.failed is True or self.brain.depth_failed is True

    def marks(self, taken: float) -> list[Mark]:
        """What the brain sees, for the picture that came in at this time."""
        return self.brain.marks(taken)

    @property
    def saw(self) -> str:
        return self.brain.saw

    @property
    def expression(self) -> str:
        if not self.brain.chasing:
            return "search"
        return "happy" if self._caught and not self._going and self._unseen() < TOO_OLD else "alert"

    @property
    def pouncing(self) -> bool:
        return bool(self.pounce and self.brain.chasing and self._pounce_until)

    def steer(self, now: float, turn_speed: float, held: Button | None) -> Button | None:
        """The button to hold right now, given the one held so far. Speed is in degrees a second."""
        if self.vision_failed:
            self._log.add("GPU vision failed", model="people" if self._sees.failed else "depth")
            self.gave_up = "GPU vision stopped. Restart the controller."
            return None
        turn_speed *= self.brain.faster
        self._heading.count(now, held, turn_speed)
        self._elapsed, self._now = now - self._now, now
        person = self._sees.person
        if person and not self._began + PICTURE_DELAY <= person.taken <= now:
            person = None
        if person and person.taken > self._newest:
            dt = person.taken - self._newest
            previous = self._target
            self._newest = person.taken
            self._target = self._heading.in_picture(person.x, person.taken)
            if self.brain.chasing and 0 < dt < TOO_OLD:
                delta = (self._target - previous + 180) % 360 - 180
                weight = min(1.0, dt / 0.6)
                self._drift += weight * (max(-60, min(60, delta / dt)) - self._drift)
            else:
                self._drift = 0.0
            self._half_person = person.width * VIEW / 2
        if self.brain.chasing and held == FORWARD:
            self._holding_since = None
            if self._driving_since is None:
                self._driving_since = now
            self.brain.drove(self._elapsed, self._heading.degrees)
        else:
            self._driving_since = None
        button = self._hunt(person, turn_speed)
        self._write_down(person, button, now)
        return button

    def _hunt(self, person: Person | None, turn_speed: float) -> Button | None:
        brain = self.brain
        if brain.failed:
            self.gave_up = "Hunt stopped. Check the local model and logs/ai.log."
        if self.gave_up:
            return None
        if not brain.chasing:
            button = self._let_brain_drive(brain, turn_speed)
            if not brain.chasing:
                return button
            self._moves = None
            self._anchor = None
            self._holding_since = None
            self._caught = False
            self._reacted = False
            self._step_used = False
            self._approach_until = 0.0
            self._close_since = 0.0
            self._nearer = self._now
            self._rest_until = 0.0
            self._turning = None
            self._going = False
            self._close = brain.manner().close
            self._met_close = person is not None and person.width >= self._close
            self._poised_since = 0.0
            self._pounce_until = None
        if self._unseen() >= REMEMBER_TARGET:
            self._gesture = None
            if self.pounce:
                # Resume a panorama instead of scouting forward at an old target.
                brain.lost(self._now, "lost sight during play, scan the room again")
            else:
                side = "left" if self._target < self._heading.degrees else "right"
                brain.remember_direction(self._now, self._target, 2 * self._half_person / VIEW, self._drift)
                brain.lost(self._now, f"lost sight of the person to the {side}, check there first")
            return None
        if person and self._unseen() < TOO_OLD:
            if self._holding_since is None:
                self._holding_since = self._now
            if (self._anchor is None or apart(self._target, self._anchor[1]) > 15
                    or not 0.70 * self._anchor[2] <= person.width <= 1.4 * self._anchor[2]):
                self._anchor = self._now, self._target, person.width
                self._confidence = person.score
            else:
                self._confidence += min(1, self._elapsed) * (person.score - self._confidence)
            limit = WEAK_STATIC_LIMIT if self._confidence < SURE else STATIC_LIMIT
            # Bounding boxes can jitter enough to reset the anchor indefinitely.
            if self._now - self._anchor[0] >= limit or self._now - self._holding_since >= STATIC_LIMIT:
                self._gesture = None
                self._pounce_until = None
                brain.dismiss(self._now, self._target)
                self.message = brain.thought
                return None
        if self.pounce:
            return self._play(person, turn_speed)
        button = self._go_to(person)
        if button or self._unseen() >= TOO_OLD or not brain.fresh_depth(self._now):
            self._gesture = None
        if self._gesture:
            return self._go_on_with_gesture(brain)
        can_step = (
            button is None
            and person is not None
            and 0 <= self._unseen() < 0.25
            and 0 < person.width < 0.38
            and self._close >= CLOSE
            and abs(person.x) <= 0.15
            and brain.room_to_approach(self._now)
        )
        if not can_step:
            self._approach_until = 0.0
        if person is None or self._unseen() >= TOO_OLD:
            self._close_since = 0.0
            self._nearer = self._now
            self.message = "Checking where I last saw you."
            return button if brain.fresh_depth(self._now) else None
        if not brain.fresh_depth(self._now):
            self._close_since = 0.0
            self._nearer = self._now
            self.message = "Waiting for a fresh depth picture."
            return None
        if button is FORWARD and not brain.clear_ahead(self._now):
            self._close_since = 0.0
            self.message = "I see you, but the way is blocked."
            if self._now - self._nearer > NO_NEARER:
                brain.cant_get_to(self._now, self._target, person.width)
            return None
        if (
            button is FORWARD
            and self._driving_since is not None
            and brain.stalled(self._now, self._driving_since)
        ):
            self._log.add("chase stalled")
            brain.cant_get_to(self._now, self._target, person.width)
            return None
        manner = brain.manner()
        if (
            button is FORWARD
            and manner.rests
            and self._driving_since is not None
            and self._now - self._driving_since > manner.drives
        ):
            self._rest_until = self._now + manner.rests
        if button is FORWARD and self._now < self._rest_until:
            self._nearer = self._now
            self._close_since = 0.0
            return None
        # Settle first so the last forward command and camera delay have cleared.
        if (
            button is None
            and not self._step_used
            and self._close_since
            and self._now - self._close_since >= 0.6
        ):
            self._step_used = True
            if can_step:
                self._approach_until = self._now + FINAL_STEP
        if self._now < self._approach_until:
            self._close_since = 0.0
            self._nearer = self._now
            self.message = "Coming a little closer."
            return FORWARD
        self.message = "I see you!" if button else "I'm close. I'll follow if you move."
        if button is FORWARD or not self._turning:
            self._nearer = self._now
        elif self._now - self._nearer > NO_NEARER:
            brain.cant_get_to(self._now, self._target, person.width)
            return None
        self._celebrate(brain, turn_speed)
        return button

    def _play(self, person: Person | None, turn_speed: float) -> Button | None:
        """One short feint per confirmed track. Never fall through to the regular approach."""
        now = self._now
        fresh = (
            person is not None
            and person.likely
            and 0 <= now - person.taken < 0.25
            and person.taken == self._newest
            and self.brain.fresh_depth(now)
        )
        self._turning = self._turn_to_target() if fresh else None
        if not fresh or self._turning:
            self._gesture = None
            self._close_since = self._poised_since = 0.0
            if self._pounce_until:
                self._pounce_until = 0.0
            self.message = "I see you!" if fresh else "Pounce paused. Checking the view."
            return self._turning
        assert person is not None
        if self._gesture:
            return self._go_on_with_gesture(self.brain)
        if self._pounce_until != 0:
            clear = (
                0 < person.width < POUNCE_WIDTH
                and abs(person.x) <= 0.15
                and person.score >= SURE
                and self.brain.room_to_pounce(now)
            )
            if not clear:
                self._pounce_until = 0.0
            elif self._pounce_until is None:
                self._poised_since = self._poised_since or now
                if now - self._poised_since < 0.35:
                    self.message = "Ready... steady..."
                    return None
                self._pounce_until = now + POUNCE_SECONDS
                self._log.add("play pounce")
            if now < self._pounce_until:
                self.message = "Pounce!"
                return FORWARD
            self._pounce_until = 0.0
        self.message = "Found you! Holding here."
        self._celebrate(self.brain, turn_speed)
        return None

    def _go_on_with_gesture(self, brain: Brain) -> Button | None:
        assert self._gesture
        if self._now >= self._gesture_until:
            step = next(self._gesture, None)
            if step is None:
                self._gesture = None
                return None
            self._step, seconds = step
            self._gesture_until = self._now + seconds
        if self._step is FORWARD and (self.pounce or not brain.room_to_approach(self._now)):
            self._gesture = None
            return None
        self._nearer = self._now
        self._close_since = 0.0
        return self._step

    def _let_brain_drive(self, brain: Brain, turn_speed: float) -> Button | None:
        self.message = brain.thought
        if not self._moves:
            self._moves = brain.moves(self._heading, lambda: self._now, turn_speed / brain.faster)
            self._step_until = self._now
        if self._now >= self._step_until:
            self._step, seconds = next(self._moves, (None, 0.0))
            self._step_until = self._now + seconds
        if self._step is FORWARD and not brain.clear_ahead(self._now):
            return None
        if self._step and not brain.fresh_depth(self._now):
            return None
        return self._step

    def _celebrate(self, brain: Brain, turn_speed: float) -> None:
        """Say so once, when it has really got to someone."""
        close = not self._going and not self._turning
        self._close_since = (self._close_since or self._now) if close else 0.0
        if not self._close_since or self._now - self._close_since <= CAUGHT_AFTER:
            return
        if not self._reacted:
            # Reconsider a quiet greeting only while the person is still close.
            self._reacted = brain.say(SPOTTED if self._met_close else CAUGHT)
        if not self._caught:
            self._caught = True
            self._log.add("caught")
            manner = brain.manner()
            steps = manner.spotted if self._met_close else manner.caught
            if steps:
                self._gesture = perform(
                    steps, turn_speed, lambda: not self.pounce and brain.room_to_approach(self._now)
                )
                self._gesture_until = 0.0

    def _unseen(self) -> float:
        return self._now - self._newest if self._newest else math.inf

    def _go_to(self, person: Person | None) -> Button | None:
        """Keep the person in the middle of the picture and drive up to them."""
        if self._unseen() < FINISH_TURN:
            self._turning = self._turn_to_target()
            if self._turning:
                return self._turning
        if person and self._unseen() < TOO_OLD:
            self._going = person.width < (self._close if self._going else 0.75 * self._close)
            return FORWARD if self._going else None
        self._going = False
        return None

    def _turn_to_target(self) -> Button | None:
        left = self._target - self._heading.degrees
        way = RIGHT if left > 0 else LEFT
        if abs(left) > max(TURN_FROM, self._half_person) or (way == self._turning and abs(left) > TURN_TO):
            return way
        return None

    def _write_down(self, person: Person | None, button: Button | None, now: float) -> None:
        doing = button.name if button else "-"
        if doing == self._logged[0] and now - self._logged[1] < 0.5:
            return
        self._logged = doing, now
        seen = {}
        if person and now - person.taken < 2:
            seen = {
                "x": round(person.x, 2),
                "width": round(person.width, 3),
                "bottom": round(person.bottom, 2),
                "score": round(person.score, 2),
                "age": round(now - person.taken, 2),
            }
        turn = round(self._target - self._heading.degrees)
        self._log.add("follow", doing=doing, heading=round(self._heading.degrees), turn=turn, **seen)
