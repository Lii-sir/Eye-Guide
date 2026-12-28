"""P5首个切片：已鉴权选点/预览/确认/手动推进；未实现自动定位推进。"""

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

    @model_validator(mode="after")
    def device_requires_fix_metadata(self):
        if self.source == "device" and (self.observed_at is None or self.accuracy_meters is None):
            raise ValueError("设备定位必须提供采集时间与精度")
        return self


class PlanWalkingRoute(ContractModel):
    device_id: UUID
    origin: RouteOrigin
    destination: MapPlace


class RouteRevision(ContractModel):
    expected_revision: int = Field(ge=0, strict=True)


class WalkingStepView(ContractModel):
    instruction: str = Field(min_length=1, max_length=300)
    distance_meters: float = Field(ge=0, le=100000)
    road: str = Field(max_length=128)
    target: GcjCoordinate | None = None


class NavigationView(ContractModel):
    route_id: UUID
    revision: int = Field(ge=0)
    state: Literal["preview", "active", "completed", "cancelled"]
    provider: Literal["amap", "demo"]
    is_demo: bool
    origin_label: str
    destination_label: str
    origin: GcjCoordinate
    destination: GcjCoordinate
    distance_meters: float = Field(ge=0)
    duration_seconds: float = Field(ge=0)
    steps: list[WalkingStepView] = Field(min_length=1, max_length=256)
    current_step_index: int = Field(ge=0)
    instruction: str
    location_state: Literal["manual", "fresh", "stale", "inaccurate", "unavailable"]
    expires_at: AwareDatetime
    progress_mode: Literal["manual"] = "manual"
    speech_priority: Literal["normal"] = "normal"
    accessibility_verified: Literal[False] = False


class CurrentNavigation(ContractModel):
    route: NavigationView | None
