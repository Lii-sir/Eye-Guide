"""无需模型和硬件的验证适配器，用于联调以及可重复的流程测试。"""

from __future__ import annotations

import time

from eyeguide.domain.session import VisionResult


class SystemClock:
    """墙钟用于原型时间戳，单调时钟用于本机处理耗时。"""

    def wall_ms(self) -> float:
        return time.time() * 1000.0

    def monotonic(self) -> float:
        # Windows Python 3.10 的 monotonic 可能仅约 15ms 分辨率；QPC 同样单调且更精细。
        return time.perf_counter()


class FakeVisionPipeline:
    """忽略图像内容并返回固定样例；返回值不是实际环境识别结论。"""

    def analyze(self, image_bytes: bytes) -> VisionResult:
        return VisionResult(
            hazard_level="none",
            hazard_summary="Fake 模拟结果，不代表通行判断",
            status="ok",
            capabilities={"obstacles": False, "depth": False, "blind_road": False},
            model_versions={"backend": "fake"},
            source="cloud",
        )
