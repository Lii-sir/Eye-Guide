"""P5路线契约：手动默认，自动推进需要显式选择和可靠的同坐标系几何上下文。"""

from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, model_validator
from eyeguide.contracts.models import ContractModel


class Coordinate(ContractModel):
    longitude: float = Field(ge=-180, le=180)
    latitude: float = Field(ge=-90, le=90)
    coordinate_system: Literal["gcj02", "wgs84"]


class GcjCoordinate(Coordinate):
    coordinate_system: Literal["gcj02"] = "gcj02"


class MapPlace(ContractModel):
    place_id: str = Field(min_length=1, max_length=128)
    name: str = Field(min_length=1, max_length=128)
    address: str = Field(max_length=256)
    point: Coordinate
    provider: str | None = Field(default=None, min_length=1, max_length=32, pattern=r"^[a-z0-9_-]+$")
    kind: Literal["unknown", "poi", "metro_station", "metro_entrance", "bus_stop", "rail_station", "entrance"] = "unknown"
    type_name: str | None = Field(default=None, min_length=1, max_length=128)
    type_code: str | None = Field(default=None, min_length=1, max_length=32)
    province: str | None = Field(default=None, min_length=1, max_length=64)
    city: str | None = Field(default=None, min_length=1, max_length=64)
    district: str | None = Field(default=None, min_length=1, max_length=64)


class PlaceSearch(ContractModel):
    keywords: str = Field(min_length=1, max_length=80)
    city: str = Field(min_length=1, max_length=64)


class PlaceResults(ContractModel):
    provider: Literal["amap", "demo"]
    is_demo: bool
    items: list[MapPlace] = Field(max_length=10)


class NavigationStatus(ContractModel):
    provider: Literal["disabled", "amap", "demo"]
    configured: bool
    is_demo: bool
    detail: Literal["disabled", "key_missing", "configured_not_verified", "demo"]
    progress_mode: Literal["manual"] = "manual"


class RouteOrigin(ContractModel):
    point: Coordinate
    label: str = Field(min_length=1, max_length=128)
    source: Literal["manual", "device"] = "manual"
    observed_at: AwareDatetime | None = None
    accuracy_meters: float | None = Field(default=None, ge=0, le=100000)
    place: MapPlace | None = None

    @model_validator(mode="after")
    def device_requires_fix_metadata(self):
        if self.source == "device" and (self.observed_at is None or self.accuracy_meters is None):
            raise ValueError("设备定位必须提供采集时间与精度")
        if self.place is not None and (self.source != "manual" or self.place.point != self.point or self.place.name != self.label):
            raise ValueError("手选起点的标识、名称和坐标必须与所选候选一致")
        return self


class PlanWalkingRoute(ContractModel):
    device_id: UUID
    origin: RouteOrigin
    destination: MapPlace


class RouteRevision(ContractModel):
    expected_revision: int = Field(ge=0, strict=True)


class AutomaticProgressChoice(RouteRevision):
    enabled: bool = Field(strict=True)
    data_use_acknowledged: bool = Field(default=False, strict=True)


class ProgressFix(RouteRevision):
    sequence: int = Field(ge=1, le=9007199254740991, strict=True)
    point: Coordinate
    observed_at: AwareDatetime
    accuracy_meters: float = Field(gt=0, le=100000)


class WalkingStepView(ContractModel):
    instruction: str = Field(min_length=1, max_length=300)
    distance_meters: float = Field(ge=0, le=100000)
    road: str = Field(max_length=128)
    target: Coordinate | None = None


class NavigationView(ContractModel):
    route_id: UUID
    revision: int = Field(ge=0)
    state: Literal["preview", "active", "completed", "cancelled"]
    provider: Literal["amap", "demo"]
    is_demo: bool
    origin_label: str
    destination_label: str
    origin_place: MapPlace | None = None
    destination_place: MapPlace | None = None
    origin: Coordinate
    destination: Coordinate
    distance_meters: float = Field(ge=0)
    duration_seconds: float = Field(ge=0)
    steps: list[WalkingStepView] = Field(min_length=1, max_length=256)
    current_step_index: int = Field(ge=0)
    instruction: str
    location_state: Literal["manual", "fresh", "stale", "inaccurate", "unavailable"]
    expires_at: AwareDatetime
    progress_mode: Literal["manual", "conservative_auto"] = "manual"
    automatic_progress_available: bool = False
    automatic_progress_blocker: Literal["coordinate_unavailable", "context_missing", "manual_finish_required",
                                        "geometry_missing", "geometry_unsupported", "map_unavailable"] | None = None
    speech_priority: Literal["normal"] = "normal"
    accessibility_verified: Literal[False] = False


class CurrentNavigation(ContractModel):
    route: NavigationView | None


class ProgressUpdate(ContractModel):
    route: NavigationView
    advanced: bool
    reason: Literal["advanced", "collecting", "replayed", "rate_limited", "stale", "inaccurate",
                    "coordinate_unavailable", "off_route", "ambiguous", "inconsistent", "manual_finish_required",
                    "context_missing", "geometry_missing", "geometry_unsupported", "map_unavailable"]
