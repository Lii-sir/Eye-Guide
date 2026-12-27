"""单个原型会话的后台处理与停止生命周期，不承担身份校验。"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

from eyeguide.domain.session import FrameJob, FrameOutput, SessionState, is_stale
from eyeguide.ports.clock import Clock
from eyeguide.ports.vision import SessionPostProcessor, VisionPipeline
from eyeguide.runtime.latest_frame_slot import LatestFrameSlot


SendMessage = Callable[[dict], Awaitable[None]]
ResultFormatter = Callable[[FrameOutput], dict]
ErrorFormatter = Callable[[FrameJob, Exception], dict]


def _default_format_result(output: FrameOutput) -> dict:
    """旧原型 V1 风格格式化器；新入口应显式传入 2.0 协议格式化器。"""
    job = output.job
    result = output.result
    should_drop = is_stale(job.client_ts_ms, output.sent_ts_ms)
    return {
        "type": "frame.result",
        "ok": True,
        "seq": job.seq,
        "payload": {
            "frame_id": job.frame_id,
            "client_ts": job.client_ts_ms,
            "server_received_ts": job.received_ts_ms,
            "server_sent_ts": output.sent_ts_ms,
            "queue_mode": "single-slot-lifo",
            "hazard_level": result.hazard_level,
            "hazard_summary": result.hazard_summary,
            "events": [],
            "boxes": [],
            "overlays": [],
            "route": None,
            "location": None,
            "imu": None,
            "frame_shape": None,
            "backend": result.model_versions.get("backend", "fake"),
            "timing": {
                "infer_delay_ms": output.infer_delay_ms,
                "result_age_ms": round(max(0.0, output.sent_ts_ms - job.client_ts_ms), 2),
                "stale_after_ms": 500.0,
                "should_drop": should_drop,
            },
        },
    }


def _default_format_error(job: FrameJob, exc: Exception) -> dict:
    return {
        "type": "error",
        "ok": False,
        "payload": {"code": "FRAME_PROCESS_FAILED", "message": "Fake frame processing failed"},
        "seq": job.seq,
    }


class SessionRuntime:
    """每条连接独立持有帧槽、计数和任务，避免连接之间共享可变处理状态。"""

    def __init__(
        self,
        session_id: str,
        generation: int,
        pipeline: VisionPipeline,
        clock: Clock,
        send: SendMessage,
        on_stopped: Callable[[str, int], None],
        *,
        post_processor: SessionPostProcessor | None = None,
        format_result: ResultFormatter | None = None,
        format_error: ErrorFormatter | None = None,
    ) -> None:
        self.session_id = session_id
        self.generation = generation
        self.state = SessionState.ACTIVE
        self.dropped_pending_frames = 0
        self.frames_received = 0
        self.frames_processed = 0
        self._pipeline = pipeline
        self._post_processor = post_processor
        self._format_result = format_result or _default_format_result
        self._format_error = format_error or _default_format_error
        self._clock = clock
        self._send = send
        self._on_stopped = on_stopped
        self._slot = LatestFrameSlot()
        self._task = asyncio.create_task(self._worker(), name=f"v2-session-{generation}")

    @property
    def pending_count(self) -> int:
        return self._slot.pending_count

    async def offer(self, job: FrameJob) -> FrameJob | None:
        """接收最新帧，返回被覆盖的等待帧；不覆盖正在分析的帧。"""
        if self.state is not SessionState.ACTIVE:
            raise RuntimeError("session is stopping")
        replaced = await self._slot.put(job)
        self.frames_received += 1
        if replaced is not None:
            self.dropped_pending_frames += 1
        return replaced

    def wake(self) -> None:
        self._slot.wake()

    async def stop(self, timeout: float = 0.1) -> bool:
        """幂等发起停止；返回 False 表示仍在停止中，而非资源已经释放。"""
        if self.state is SessionState.ACTIVE:
            self.state = SessionState.STOPPING
            discarded = await self._slot.close()
            if discarded is not None:
                self.dropped_pending_frames += 1
        if self.state is SessionState.STOPPED:
            return True
        try:
            # shield 防止 wait_for 超时取消 worker；线程里的分析调用仍须真实结束。
            await asyncio.wait_for(asyncio.shield(self._task), timeout)
        except asyncio.TimeoutError:
            return False
        return True

    async def wait_stopped(self) -> None:
        """供摘要收尾等待实际结束，不因等待方取消而提前取消底层任务。"""
        await asyncio.shield(self._task)

    async def _worker(self) -> None:
        try:
            while self.state is SessionState.ACTIVE:
                job = await self._slot.take()
                if self.state is not SessionState.ACTIVE:
                    break
                if job is None:
                    continue
                started = self._clock.monotonic()
                try:
                    # 当前用线程承载同步推理；生产推理进程与全局调度属于后续阶段。
                    result = await asyncio.to_thread(self._pipeline.analyze, job.image_bytes)
                    if self._post_processor is not None:
                        result = self._post_processor.process(job, result)
                except Exception as exc:
                    if self.state is SessionState.ACTIVE:
                        try:
                            await self._send(self._format_error(job, exc))
                        except Exception:
                            break
                    continue
                self.frames_processed += 1
                if self.state is not SessionState.ACTIVE:
                    # 分析已经完成也要抑制停止后返回的结果，计数仍如实保留。
                    continue
                output = FrameOutput(
                    job=job,
                    result=result,
                    infer_delay_ms=round((self._clock.monotonic() - started) * 1000.0, 2),
                    sent_ts_ms=self._clock.wall_ms(),
                )
                try:
                    await self._send(self._format_result(output))
                except Exception:
                    break
        finally:
            # 正常停止或发送失败都要通知管理器移除该代次，避免残留活动记录。
            self.state = SessionState.STOPPED
            self._on_stopped(self.session_id, self.generation)
