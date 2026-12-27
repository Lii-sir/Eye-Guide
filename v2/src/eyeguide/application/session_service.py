"""原型的提交帧用例：封装任务、交给运行时，并返回接收与替换信息。"""

from __future__ import annotations

from dataclasses import dataclass

from eyeguide.domain.session import FrameJob
from eyeguide.ports.clock import Clock
from eyeguide.runtime.session_runtime import SessionRuntime


@dataclass(frozen=True, slots=True)
class AcceptedFrame:
    """接收回执所需数据；replaced 表示被新帧覆盖且尚未执行的帧。"""

    job: FrameJob
    replaced: FrameJob | None
    dropped_pending_frames: int


class SessionService:
    """编排提交动作，不直接读 WebSocket、写数据库或调用真实模型。"""

    def __init__(self, clock: Clock) -> None:
        self._clock = clock

    async def submit_frame(
        self,
        runtime: SessionRuntime,
        frame_id: str,
        seq: int,
        client_ts_ms: float,
        image_bytes: bytes,
    ) -> AcceptedFrame:
        # 收到时间由服务端时钟补充，frame_id/seq 保留用于结果与请求对应。
        job = FrameJob(frame_id, seq, client_ts_ms, image_bytes, self._clock.wall_ms(),
                       self._clock.monotonic() * 1000)
        replaced = await runtime.offer(job)
        return AcceptedFrame(job, replaced, runtime.dropped_pending_frames)
