"""Hunt map. Local coordinates are relative to the start of this hunt only."""

import json
import math
import time
from collections import deque
from dataclasses import asdict, dataclass
from pathlib import Path

from controller.robot import RobotError
from hunt.steering import apart


def room_inventory(robot):
    """MIoT room-information is a list of IDs and names, not a live pose."""
    try:
        data = json.loads(robot.get((2, 16), timeout=0.8, tries=1)[0])
        rooms = {int(r["id"]): r["name"].strip() for r in data["rooms"] if r["name"].strip()}
        return int(data["map_uid"]), rooms
    except (RobotError, ValueError, TypeError, IndexError, KeyError, AttributeError, OSError):
        return None, {}


@dataclass
class Exit:
    at: tuple[float, float]
    description: str
    other: int | None = None
    failures: int = 0
    crossings: int = 0


class Search:
    def __init__(self, inventory=(None, {}), directory: Path | None = None):
        uid, self.names = inventory
        self.file = directory / f"hunt-map-{uid}.json" if directory and uid is not None else None
        self.links = set()
        self.map_links = set()
        if self.file:
            try:
                saved = json.loads(self.file.read_text(encoding="utf-8"))
                if saved["names"] == {str(k): v for k, v in self.names.items()}:
                    self.links = {(a, b) for a, b in saved["links"] if a in self.names and b in self.names}
            except (OSError, ValueError, KeyError, TypeError):
                self.links = set()
        self.room = 0
        self.exits = {0: []}
        self.labels = {}
        self.scanned = set()
        self.last_scan = {}
        self.recent = deque(maxlen=6)
        self.departures = deque(maxlen=10)
        self.pending_departure = None
        self.parent = {}
        self.idle = 0
        self.choice = None
        self.reason = ""
        self.done = ""

    @property
    def remaining(self):
        return [v for k, v in self.names.items() if k not in self.labels.values()]

    def _identify(self, label):
        matches = [k for k, name in self.names.items() if name.casefold() == label.casefold()]
        return matches[0] if len(matches) == 1 else None

    def align(self, confirmed):
        if confirmed is not None and confirmed in self.names:
            # Associate measured room IDs even if a chase crossed an unobserved door.
            existing = next((node for node, key in self.labels.items() if key == confirmed), None)
            if existing is not None:
                self.room = existing
            elif self.room in self.labels:
                self.room = len(self.exits)
                self.exits[self.room] = []

    def scan(self, label, confirmed=None):
        self.align(confirmed)
        self.last_scan[self.room] = time.monotonic()
        self.recent.append(self.room)
        self.idle += 1
        if label and self.room not in self.scanned:
            self.scanned.add(self.room)
            if not self.names:
                self.idle = 0
        key = confirmed if confirmed in self.names else self._identify(label)
        if key is not None and self.room not in self.labels:
            if key not in self.labels.values():
                self.labels[self.room] = key
                self.idle = 0
        for edge in self.exits[self.room]:
            if self.room in self.labels and edge.other in self.labels:
                a, b = self.labels[self.room], self.labels[edge.other]
                self.links.update([(a, b), (b, a)])
        if self.names and not self.remaining:
            self.done = "All saved rooms appear scanned. Coverage is estimated."
        elif self.idle >= 10:
            self.done = "Search paused after 10 scans without progress. Coverage incomplete."

    def _route(self):
        """Find unfinished branches, including rooms due for another patrol pass."""
        queue = deque([(self.room, None)])
        seen = {self.room}
        while queue:
            node, first = queue.popleft()
            for edge in self.exits[node]:
                if edge.failures >= 2:
                    continue
                if edge.other is None:
                    if first:
                        return first
                elif edge.other not in seen:
                    if edge.other not in self.scanned:
                        return first or edge
                    seen.add(edge.other)
                    queue.append((edge.other, first or edge))
        return self.parent.get(self.room)

    def plan(self, ways, here, beyond, preferred=None, prediction=None):
        # Local odometry still works when the saved floor pose is frozen. A loop
        # may even have created different room nodes for the same viewpoint.
        nearby = [heading for xy, heading in self.departures if math.dist(xy, here[:2]) < 0.7]
        self.pending_departure = None
        choice = None
        if len(nearby) >= 2:
            alternatives = [w for w in ways if sum(apart(w.heading, old) <= 30 for old in nearby) < 2]
            if alternatives and len(alternatives) < len(ways):
                choice = self._select(alternatives, here, beyond, preferred, prediction)
                if choice is not None:
                    self.reason = "try another direction"
        if choice is None:
            choice = self._select(ways, here, beyond, preferred, prediction)
        if choice is not None:
            self.pending_departure = here[:2], choice.heading
        return choice

    def _select(self, ways, here, beyond, preferred, prediction):
        self.choice = None
        doors, floor = [], []
        edges = self.exits[self.room]
        for way in ways:
            if way.goal is None:
                floor.append(way)
                continue
            angle = math.radians(way.heading)
            at = way.goal[0] - beyond * math.sin(angle), way.goal[1] - beyond * math.cos(angle)
            edge = min(edges, key=lambda e: math.dist(at, e.at), default=None)
            if edge is None or math.dist(at, edge.at) > 0.85:
                edge = Exit(at, way.behind)
                edges.append(edge)
            if edge.failures < 2:
                doors.append((way, edge))
        # A chase may have ended beside an opening. Use the estimate once,
        # only when the camera also found an unobstructed doorway.
        if prediction is not None:
            matches = [(w, e) for w, e in doors if not e.failures and apart(w.heading, prediction) < 30]
            if matches:
                way, self.choice = min(matches, key=lambda pair: apart(pair[0].heading, prediction))
                self.reason = "check last direction of travel"
                return way
        recent = list(self.recent)
        repeated_cycle = len(recent) == 6 and recent[:3] == recent[3:]
        if len(recent) >= 4 and (len(set(recent)) <= 2 or repeated_cycle):
            alternatives = [(w, e) for w, e in doors if not e.failures and e.other not in self.recent]
            if alternatives:
                way, self.choice = min(alternatives, key=lambda pair: (
                    self.last_scan.get(pair[1].other, -math.inf), pair[0].known, -pair[0].metres
                ))
                self.reason = "leave repeated route"
                return way
            if any(not w.known for w in floor):
                self.reason = "look around the corner"
                return max(floor, key=lambda w: w.sort_key())
        for way, edge in doors:
            if way is preferred and not edge.failures:
                self.choice = edge
                self.reason = "Xiaomi doorway aligned with camera"
                return way
        if preferred is not None and any(w is preferred for w in floor) and not preferred.known:
            self.reason = "open floor toward Xiaomi doorway"
            return preferred
        route = self._route()
        fresh = [(w, e) for w, e in doors if e.other is None]
        if fresh:

            def priority(pair):
                w, e = pair
                hint = next(
                    (k for k, name in self.names.items() if name.casefold() in w.behind.casefold()), None
                )
                useful = hint is not None and hint not in self.labels.values()
                linked = (self.labels.get(self.room), hint) in (self.links | self.map_links)
                return e.failures, not useful, w.known, not linked, -w.metres

            chosen, self.choice = min(fresh, key=priority)
            self.reason = "explore exit"
            return chosen
        target = next((e for e in edges if e.other is None and e.failures < 2), route)
        if floor and target and target.failures < 2 and not any(edge is target for _, edge in doors):
            bearing = math.degrees(math.atan2(target.at[0] - here.x, target.at[1] - here.y))
            approach = min(floor, key=lambda w: apart(w.heading, bearing))
            if apart(approach.heading, bearing) <= 35:
                self.reason = "look for remembered doorway"
                return approach
        if doors:
            chosen, self.choice = min(
                doors,
                key=lambda pair: (pair[1].failures, pair[1] is not route,
                                  self.last_scan.get(pair[1].other, -math.inf),
                                  pair[1].crossings, -pair[0].metres),
            )
            self.reason = "backtrack"
            return chosen
        if not floor:
            self.reason = "rescan"
            return None
        self.reason = "change viewpoint"
        return max(floor, key=lambda w: w.sort_key())

    def finish(self, reached, interrupted):
        if self.pending_departure and not interrupted:
            self.departures.append(self.pending_departure)
        self.pending_departure = None
        edge = self.choice
        self.choice = None
        if edge is None or interrupted:
            return
        if not reached:
            edge.failures += 1
            return
        edge.crossings += 1
        edge.failures = 0
        if edge.other is None:
            edge.other = len(self.exits)
            back = Exit(edge.at, "return", self.room)
            self.exits[edge.other] = [back]
            self.parent[edge.other] = back
        self.room = edge.other

    def save(self, log, at):
        snapshot = dict(
            names=self.names,
            map_links=sorted(self.map_links),
            links=sorted(self.links),
            current=self.room,
            at=at,
            labels=self.labels,
            scanned=sorted(self.scanned),
            seconds_since_scan={room: round(time.monotonic() - stamp, 1)
                                for room, stamp in self.last_scan.items()},
            remaining=self.remaining,
            doors={k: [asdict(e) for e in v] for k, v in self.exits.items()},
            decision=self.done or self.reason,
        )
        log.add("room search", **snapshot)
        if self.file:
            try:
                tmp = self.file.with_suffix(".tmp")
                tmp.write_text(json.dumps(snapshot, indent=2), encoding="utf-8")
                tmp.replace(self.file)
            except OSError:
                log.add("map save failed")
