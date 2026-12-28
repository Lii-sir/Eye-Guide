"""保守的单步推进证据：只保留3个投影观测，不存坐标轨迹，不判断安全到达。"""

from collections import deque
from dataclasses import dataclass, field
import math


def xy(point, origin):
    # 仅用于局部步行段，长距离/极区/跨日期线由资格检查拒绝。
    return ((point.longitude-origin.longitude)*111320*math.cos(math.radians(origin.latitude)),
            (point.latitude-origin.latitude)*111320)


def projection(point, path):
    origin = path[0]
    px, py = xy(point, origin)
    length, candidates = 0., []
    for a, b in zip(path, path[1:]):
        ax, ay = xy(a, origin); bx, by = xy(b, origin)
        dx, dy = bx-ax, by-ay
        segment = math.hypot(dx, dy)
        if segment < .1:
            continue
        t = max(0., min(1., ((px-ax)*dx+(py-ay)*dy)/(segment*segment)))
        candidates.append((math.hypot(px-ax-t*dx, py-ay-t*dy), length+t*segment))
        length += segment
    return length, sorted(candidates)


def blocker(route, index):
    if route.origin.coordinate_system != "wgs84":
        return "coordinate_unavailable"
    if not route.progress_context_complete:
        return "context_missing"
    if index >= len(route.steps)-1:
        return "manual_finish_required"
    a, b = route.steps[index:index+2]
    if len(a.polyline) < 2 or len(b.polyline) < 2:
        return "geometry_missing"
    if (abs(a.polyline[0].latitude) > 75 or any(abs(p.longitude-a.polyline[0].longitude) > .02
            or abs(p.latitude-a.polyline[0].latitude) > .02 for p in (*a.polyline, *b.polyline))):
        return "geometry_unsupported"
    distance = math.hypot(*xy(a.polyline[-1], b.polyline[0]))
    la, _ = projection(a.polyline[0], a.polyline)
    lb, _ = projection(b.polyline[0], b.polyline)
    if distance > 2 or not 30 <= la <= 1000 or not 25 <= lb <= 1000:
        return "geometry_unsupported"
    return None


@dataclass
class ProgressWindow:
    last_sequence: int = 0
    last_observed: float = 0.
    next_request: float = 0.
    samples: deque = field(default_factory=lambda: deque(maxlen=3))

    def reset(self, reason):
        self.samples.clear()
        return False, reason

    def observe(self, route, index, fix, now_wall, now_mono):
        if fix.sequence <= self.last_sequence:
            return self.reset("replayed")
        self.last_sequence = fix.sequence
        if now_mono < self.next_request:
            return self.reset("rate_limited")
        self.next_request = now_mono + 2
        observed = fix.observed_at.timestamp()
        if not -1 <= now_wall-observed <= 5:
            return self.reset("stale")
        if observed <= self.last_observed:
            return self.reset("replayed")
        self.last_observed = observed
        if not 0 < fix.accuracy_meters <= 4:
            return self.reset("inaccurate")
        if fix.point.coordinate_system != route.origin.coordinate_system:
            return self.reset("coordinate_unavailable")
        a, b = route.steps[index:index+2]
        path = (*a.polyline, *b.polyline[1:])
        current_length, _ = projection(a.polyline[0], a.polyline)
        _, candidates = projection(fix.point, path)
        error, along = candidates[0]
        if error+fix.accuracy_meters > 4:
            return self.reset("off_route")
        # 同一路线回折/交叉的两个可能投影，或供应商提供的相关岔路/平行路，均拒绝。
        if any(abs(other-along) > 8 and distance <= error+2*fix.accuracy_meters
               for distance, other in candidates[1:]):
            return self.reset("ambiguous")
        for alternative in route.ambiguous_paths:
            _, choices = projection(fix.point, alternative)
            if not choices or choices[0][0] <= fix.accuracy_meters+6:
                return self.reset("ambiguous")
        if self.samples:
            previous_time, previous_along, _ = self.samples[-1]
            delta = observed-previous_time
            if not 2 <= delta <= 6 or along < previous_along-1 or abs(along-previous_along)/delta > 3:
                return self.reset("inconsistent")
        self.samples.append((observed, along, fix.accuracy_meters))
        if len(self.samples) < 3:
            return False, "collecting"
        first, last = self.samples[0], self.samples[-1]
        # 先在当前段末端内侧，再沿正确方向进入下一段至少8米+误差；一次只推进一项。
        if (4 <= last[0]-first[0] <= 12
                and current_length-18 <= first[1] <= current_length-6-first[2]
                and current_length+8+last[2] <= last[1] <= current_length+18
                and last[1]-first[1] >= 12):
            self.samples.clear()
            return True, "advanced"
        return False, "collecting"
