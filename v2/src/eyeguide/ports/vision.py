from __future__ import annotations

from typing import Protocol

from eyeguide.domain.session import FrameJob, VisionResult


class VisionPipeline(Protocol):
    """无状态单帧推理端口；可由多会话共享或转发到独立推理进程。"""

    def analyze(self, image_bytes: bytes) -> VisionResult: ...


class SessionPostProcessor(Protocol):
    """每会话独立的有状态后处理端口（跟踪、风险聚合、冷却去重），严禁跨会话共享。"""

    def process(self, job: FrameJob, raw_result: VisionResult) -> VisionResult: ...
