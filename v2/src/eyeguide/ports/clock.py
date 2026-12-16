from __future__ import annotations

from typing import Protocol


class Clock(Protocol):
    """隔离时钟依赖，测试时可替换；wall_ms 单位毫秒，monotonic 单位秒。"""

    def wall_ms(self) -> float: ...

    def monotonic(self) -> float: ...
