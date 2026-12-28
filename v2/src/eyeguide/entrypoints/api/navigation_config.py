"""地图装配只在入口读配置；应用层仅依赖WalkingMap端口。"""

import os
from eyeguide.adapters.amap_walking import AmapWalking, UnavailableWalking
from eyeguide.application.navigation_service import NavigationService


def build_navigation_service(clock):
    name = os.environ.get("EYEGUIDE_NAVIGATION_PROVIDER", "disabled")
    if name not in ("disabled", "amap"):
        raise ValueError("地图只支持 disabled/amap；演示必须由本机入口显式注入")
    return NavigationService(AmapWalking() if name == "amap" else UnavailableWalking(), clock)
