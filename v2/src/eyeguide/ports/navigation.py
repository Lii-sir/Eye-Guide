"""地图供应商端口，与图像推理和会话调度分离。"""

from typing import Protocol
from eyeguide.domain.navigation import GeoPoint, Place, WalkingRoute


class WalkingMap(Protocol):
    name: str
    available: bool

    def search(self, keywords: str, city: str) -> tuple[Place, ...]: ...
    def walking(self, origin: GeoPoint, destination: GeoPoint) -> WalkingRoute: ...
