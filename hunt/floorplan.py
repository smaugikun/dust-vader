"""Xiaomi's saved room grid and matched openings. World distances are millimetres."""

import base64
import json
import math
import zlib
from collections import deque
from itertools import combinations

from hunt.steering import apart


def bounds(points):
    x, y = points[::2], points[1::2]
    return min(x) - 230, min(y) - 230, max(x) + 230, max(y) + 230


class FloorPlan:
    def __init__(self, data, inventory):
        uid, self.names = inventory
        if data["uid"] != uid or data["names"] != {str(k): v for k, v in self.names.items()}:
            raise ValueError("Different inventory")
        self.map_id = int(data["map_id"])
        self.x, self.y = int(data["origin_x"]), int(data["origin_y"])
        self.w, self.h, self.step = int(data["width"]), int(data["height"]), int(data["resolution"])
        if not (self.w > 0 and self.h > 0 and self.w * self.h <= 4000000 and 0 < self.step <= 100):
            raise ValueError("Grid dimensions")
        raw = zlib.decompressobj()
        self.grid = raw.decompress(base64.b64decode(data["map_data"]), self.w * self.h + 1)
        if not raw.eof or len(self.grid) != self.w * self.h:
            raise ValueError("Grid size")
        self.excluded = [bounds(r["fb_point"]) for r in data["fb_regions"]]
        self.excluded += [bounds(w["wall_points"]) for w in data["fb_walls"]]
        self.doors = {}
        openings = []
        for rid, segment in data["openings"]:
            x, y, u, v = segment
            if rid in self.names and 550 <= math.hypot(u - x, v - y) <= 3000:
                openings.append((rid, (x, y), (u, v)))
        for (a, p, q), (b, r, s) in combinations(openings, 2):
            if (
                a == b
                or min(max(math.dist(p, r), math.dist(q, s)), max(math.dist(p, s), math.dist(q, r))) > 150
            ):
                continue
            center = tuple(sum(axis) / 4 for axis in zip(p, q, r, s))
            self.doors[a, b] = self.doors[b, a] = center
        self.reset()

    @classmethod
    def load(cls, directory, inventory):
        try:
            return cls(json.loads((directory / "xiaomi-floor.json").read_text(encoding="utf-8")), inventory)
        except (OSError, ValueError, TypeError, KeyError, IndexError, OverflowError, zlib.error):
            return None

    def reset(self):
        self.samples = deque(maxlen=16)
        self.active = False
        self.seen = []

    def room_at(self, x, y):
        col, row = round((x - self.x) / self.step), round((y - self.y) / self.step)
        if 0 <= col < self.w and 0 <= row < self.h:
            room = self.grid[row * self.w + col]
            if room in self.names:
                return room
        return None

    def blocked(self, p, q):
        # Conservative rectangles around virtual walls and forbidden polygons.
        steps = max(1, math.ceil(math.dist(p, q) / 50))
        for i in range(steps + 1):
            x, y = (a + (b - a) * i / steps for a, b in zip(p, q))
            if any(l <= x <= r and t <= y <= b for l, t, r, b in self.excluded):
                return True
        return False

    def observe(self, now, map_id, raw, heading):
        try:
            if map_id != self.map_id:
                self.reset()
                return
            pos = json.loads(raw)["position"]
            x, y, yaw = (int(pos[k]) for k in ("x", "y", "yaw"))
            room = self.room_at(x, y)
            if room is None or abs(yaw) > 6300:
                self.reset()
                return
            self.active = True
            self.samples.append((now, room, (x, y), math.degrees(yaw / 1000), heading))
        except (ValueError, KeyError, TypeError, OverflowError):
            self.reset()

    def locate(self, began, now):
        # A recently polled value may be frozen. Demand two yaw changes consistent
        # with actual right turns during this panorama before trusting coordinates.
        samples = [s for s in self.samples if s[0] >= began]
        # For the log: what the vacuum reported while it turned, to see why a pose was refused.
        self.seen = [[round(s[0] - began, 1), s[1], round(s[3]), round(s[4])] for s in samples]
        if len(samples) < 3 or not 0 <= now - samples[-1][0] <= 1.6:
            return None
        _, room, xy, yaw, heading = samples[-1]
        if any(s[1] != room or math.dist(xy, s[2]) > 350 for s in samples):
            return None
        matches = 0
        for a, b in zip(samples, samples[1:]):
            turn = b[4] - a[4]
            if 18 <= turn <= 135:
                if apart(a[3], b[3]) <= 10 or apart(a[3] - b[3], turn) >= 18:
                    matches = 0  # Earlier motion cannot certify a now-frozen yaw.
                else:
                    matches += 1
        if matches < 2 or self.blocked(xy, xy):
            return None
        return room, xy, yaw + heading

    def frontiers(self, room, first, visited):
        """Count distinct unsearched rooms reachable without recrossing this room."""
        queue = deque([(first, 1)])
        seen = {room, first}
        distances = []
        while queue:
            node, distance = queue.popleft()
            if node not in visited:
                distances.append(distance)
                continue  # Don't assume we can traverse an unexplored room.
            for (a, b), point in self.doors.items():
                if a != node or b in seen or self.blocked(point, point):
                    continue
                seen.add(b)
                queue.append((b, distance + 1))
        return distances

    def allowed(self, pose, way, here):
        _, xy, offset = pose
        length = math.dist(here[:2], way.goal) if way.goal else way.metres
        if not math.isfinite(length) or not 0 < length < 100:
            return False
        angle = math.radians(offset - way.heading)
        end = xy[0] + 1000 * length * math.cos(angle), xy[1] + 1000 * length * math.sin(angle)
        return not self.blocked(xy, end)

    def nearby_doors(self, pose):
        """Bearings in the controller frame, only for openings in the current room."""
        room, xy, offset = pose
        for (a, b), point in self.doors.items():
            if a == room and not self.blocked(xy, point):
                bearing = offset - math.degrees(math.atan2(point[1] - xy[1], point[0] - xy[0]))
                yield b, bearing, math.dist(xy, point) / 1000

    def guide(self, pose, visited, ways):
        room, xy, offset = pose
        candidates = []
        for target, bearing, metres in self.nearby_doors(pose):
            distances = self.frontiers(room, target, visited)
            if not distances:
                continue
            nearest = distances[0]
            # Only rank existing camera/depth candidates. Never generate a motor command.
            for way in ways:
                error = apart(way.heading, bearing)
                if error > (24 if way.goal else 17):
                    continue
                angle = math.radians(offset - way.heading)
                distance = metres * 1000 + 600
                end = xy[0] + distance * math.cos(angle), xy[1] + distance * math.sin(angle)
                if not self.blocked(xy, end):
                    # Prefer direct searches. Break equal-hop ties using visible
                    # doorways, coverage through this branch, then camera alignment.
                    rank = (nearest, way.goal is None, -distances.count(nearest),
                            way.known, error, metres, target)
                    candidates.append((rank, target, way))
        if not candidates:
            return None
        _, target, chosen = min(candidates, key=lambda c: c[0])
        return target, chosen
