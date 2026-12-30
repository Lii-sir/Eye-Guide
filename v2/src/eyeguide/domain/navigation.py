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
    provider: str | None = None
    kind: str = "unknown"
    type_name: str | None = None
    type_code: str | None = None
    province: str | None = None
    city: str | None = None
    district: str | None = None


@dataclass(frozen=True)
class WalkingStep:
    instruction: str
    distance_meters: float
    road: str = ""
    target: GeoPoint | None = None
    polyline: tuple[GeoPoint, ...] = ()

    def __post_init__(self):
        if (not isinstance(self.instruction, str) or not self.instruction.strip() or len(self.instruction) > 300
                or not math.isfinite(self.distance_meters) or not 0 <= self.distance_meters <= 100000
                or len(self.polyline) > 256):
            raise ValueError("路线步骤无效")


@dataclass(frozen=True)
class WalkingRoute:
    provider: str
    origin: GeoPoint
    destination: GeoPoint
    distance_meters: float
    duration_seconds: float
    steps: tuple[WalkingStep, ...]
    # 仅适配器掌握同坐标系、相关岔路/平行路上下文时可置true；不是通行安全认证。
    progress_context_complete: bool = False
    ambiguous_paths: tuple[tuple[GeoPoint, ...], ...] = ()

    def __post_init__(self):
        if (self.provider not in ("amap", "demo")
                or self.destination.coordinate_system != self.origin.coordinate_system or not 1 <= len(self.steps) <= 256
                or not math.isfinite(self.distance_meters) or not 0 <= self.distance_meters <= 100000
                or not math.isfinite(self.duration_seconds) or not 0 <= self.duration_seconds <= 172800
                or sum(len(step.polyline) for step in self.steps) > 4096
                or len(self.ambiguous_paths) > 16 or any(not 2 <= len(path) <= 128 for path in self.ambiguous_paths)
                or any(step.target is not None and step.target.coordinate_system != self.origin.coordinate_system for step in self.steps)
                or any(point.coordinate_system != self.origin.coordinate_system for step in self.steps for point in step.polyline)
                or any(point.coordinate_system != self.origin.coordinate_system for path in self.ambiguous_paths for point in path)):
            raise ValueError("步行路线无效或超出本阶段范围")
