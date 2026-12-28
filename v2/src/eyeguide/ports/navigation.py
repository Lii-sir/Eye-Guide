"""地图供应商端口，与图像推理和会话调度分离。"""

from typing import Protocol
from eyeguide.domain.navigation import GeoPoint, Place, WalkingRoute


class WalkingMap(Protocol):
    """返回显式坐标系的路线。步骤折线/相关歧义路径为可选、有界的数据端口。

    progress_context_complete默认false：没有可靠同系几何与相邻道路上下文时必须手动。
    不允许由业务层猜测坐标转换或对每个定位发起外部地图请求来填补此缺口。
    """
    name: str
    available: bool

    def search(self, keywords: str, city: str) -> tuple[Place, ...]: ...
    def walking(self, origin: GeoPoint, destination: GeoPoint) -> WalkingRoute: ...
