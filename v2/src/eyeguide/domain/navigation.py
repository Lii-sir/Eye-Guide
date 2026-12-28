"""步行路线值对象；路线指令不代表道路无障碍或可安全通行。"""

from dataclasses import dataclass
import math


@dataclass(frozen=True)
class GeoPoint:
    longitude: float
    latitude: float
    coordinate_system: str = "gcj02"

    def __post_init__(self):
        if (not math.isfinite(self.longitude) or not math.isfinite(self.latitude)
                or not -180 <= self.longitude <= 180 or not -90 <= self.latitude <= 90
                or self.coordinate_system not in ("gcj02", "wgs84")):
            raise ValueError("坐标/坐标系无效")


@dataclass(frozen=True)
class Place:
    place_id: str
    name: str
    address: str
    point: GeoPoint


@dataclass(frozen=True)
class WalkingStep:
    instruction: str
    distance_meters: float
    road: str = ""
    target: GeoPoint | None = None

    def __post_init__(self):
        if (not isinstance(self.instruction, str) or not self.instruction.strip() or len(self.instruction) > 300
                or not math.isfinite(self.distance_meters) or not 0 <= self.distance_meters <= 100000):
            raise ValueError("路线步骤无效")


@dataclass(frozen=True)
class WalkingRoute:
    provider: str
    origin: GeoPoint
    destination: GeoPoint
    distance_meters: float
    duration_seconds: float
    steps: tuple[WalkingStep, ...]

    def __post_init__(self):
        if (self.provider not in ("amap", "demo") or self.origin.coordinate_system != "gcj02"
                or self.destination.coordinate_system != "gcj02" or not 1 <= len(self.steps) <= 256
                or not math.isfinite(self.distance_meters) or not 0 <= self.distance_meters <= 100000
                or not math.isfinite(self.duration_seconds) or not 0 <= self.duration_seconds <= 172800):
            raise ValueError("步行路线无效或超出本阶段范围")
