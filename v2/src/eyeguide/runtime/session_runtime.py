"""单会话的最新帧、推理派发与停止生命周期；身份校验由入口负责。"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from collections.abc import Awaitable, Callable

from eyeguide.domain.session import BlindRoadAssessment, FrameJob, FrameOutput, SessionState, is_stale
from eyeguide.ports.clock import Clock
from eyeguide.ports.vision import SessionPostProcessor, VisionPipeline
from eyeguide.ports.inference import FrameInference, InferenceStopped
from eyeguide.runtime.latest_frame_slot import LatestFrameSlot


SendMessage = Callable[[dict], Awaitable[bool | None]]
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
        pipeline: VisionPipeline | None,
        clock: Clock,
        send: SendMessage,
        on_stopped: Callable[[str, int], None],
        *,
        post_processor: SessionPostProcessor | None = None,
        format_result: ResultFormatter | None = None,
        format_error: ErrorFormatter | None = None,
        inference_worker: FrameInference | None = None,
        user_id: str = "",
        result_ttl_ms: float | None = None,
        timing_sink=None,
        diagnostics=None,
    ) -> None:
        self.session_id = session_id
        self.generation = generation
        self.state = SessionState.ACTIVE
        self.dropped_pending_frames = 0
        self.frames_received = 0
        self.frames_processed = 0
        self._pipeline = pipeline
        self._inference = inference_worker
        self._user_id = user_id
        self._inference_key = f"{session_id}:{generation}"
        self._result_ttl_ms = result_ttl_ms
        self._timing_sink = timing_sink
        self._diagnostics = diagnostics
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
        if self._diagnostics:
            self._diagnostics.inc("frames_accepted")
        if replaced is not None:
            self.dropped_pending_frames += 1
            if self._diagnostics:
                self._diagnostics.inc("frames_dropped_replaced")
        return replaced

    def wake(self) -> None:
        self._slot.wake()

    def capabilities_snapshot(self) -> dict:
        provider = self._inference or self._pipeline
        caps = getattr(provider, "capabilities_snapshot", lambda: {})()
        versions = getattr(provider, "model_versions_snapshot", lambda: {"backend": "fake"})()
        return {"backend": versions.get("backend", "fake"),
                **{name: bool(caps.get(name, False)) for name in ("obstacles", "depth", "blind_road")}}

    async def stop(self, timeout: float = 0.1) -> bool:
        """幂等发起停止；返回 False 表示仍在停止中，而非资源已经释放。"""
        if self.state is SessionState.ACTIVE:
            self.state = SessionState.STOPPING
            discarded = await self._slot.close()
            if discarded is not None:
                self.dropped_pending_frames += 1
                if self._diagnostics:
                    self._diagnostics.inc("frames_dropped_stop_pending")
            if self._inference is not None:
                self._inference.cancel_waiting(self._inference_key)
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
                await self._slot.wait_ready()
                if self.state is not SessionState.ACTIVE:
                    break
                job = None
                try:
                    if self._inference is not None:
                        async with self._inference.turn(self._inference_key, self._user_id):
                            if self.state is not SessionState.ACTIVE:
                                break
                            # 等轮到该用户再取帧，排队期间仍可替换旧帧。
                            job = await self._slot.take()
                            if job is None:
                                continue
                            started = self._clock.monotonic()
                            result = await self._inference.infer(self._inference_key, job)
                    else:
                        job = await self._slot.take()
                        if job is None:
                            continue
                        started = self._clock.monotonic()
                        result = await asyncio.to_thread(self._pipeline.analyze, job.image_bytes)
                    model_done = self._clock.monotonic()
                    expired = (self._result_ttl_ms is not None and job.received_elapsed_ms is not None
                               and self._clock.monotonic() * 1000 - job.received_elapsed_ms > self._result_ttl_ms)
                    if expired and result.status == "ok":
                        result = replace(result, status="expired", hazard_level="unknown", detections=(),
                                         blind_road=BlindRoadAssessment(), speech=None,
                                         depth=replace(result.depth, status="unknown", regions=(), map=None)
                                         if result.depth is not None else None)
                    if self._post_processor is not None and self.state is SessionState.ACTIVE:
                        result = self._post_processor.process(job, result)
                    fusion_done = self._clock.monotonic()
                    if self._diagnostics:
                        received = job.received_elapsed_ms / 1000 if job.received_elapsed_ms is not None else started
                        self._diagnostics.observe("queue_ms", max(0, started - received) * 1000)
                        self._diagnostics.observe("inference_ms", (model_done - started) * 1000)
                except InferenceStopped:
                    break
                except Exception as exc:
                    if job is None:
                        job = await self._slot.take()
                    if self._diagnostics:
                        if job is not None:
                            self._diagnostics.inc("frames_failed")
                        self._diagnostics.error("MODEL_UNAVAILABLE", "runtime", session_id=self.session_id)
                    if self.state is SessionState.ACTIVE and job is not None:
                        try:
                            await self._send(self._format_error(job, exc))
                        except Exception:
                            break
                    continue
                self.frames_processed += 1
                if self._diagnostics:
                    self._diagnostics.inc("frames_processed")
                    if result.status == "expired":
                        self._diagnostics.inc("frames_expired")
                if self.state is not SessionState.ACTIVE:
                    # 分析已经完成也要抑制停止后返回的结果，计数仍如实保留。
                    if self._diagnostics:
                        self._diagnostics.inc("results_suppressed_stop")
                    continue
                output = FrameOutput(
                    job=job,
                    result=result,
                    infer_delay_ms=round((self._clock.monotonic() - started) * 1000.0, 2),
                    sent_ts_ms=self._clock.wall_ms(),
                )
                try:
                    send_started = self._clock.monotonic()
                    delivered = await self._send(self._format_result(output))
                    if self._diagnostics:
                        self._diagnostics.inc("results_sent" if delivered is not False else "results_suppressed_send")
                        self._diagnostics.observe("send_ms", (self._clock.monotonic() - send_started) * 1000)
                        if delivered is not False:
                            received = job.received_elapsed_ms / 1000 if job.received_elapsed_ms is not None else started
                            self._diagnostics.observe("server_result_age_ms", (self._clock.monotonic() - received) * 1000)
                    if self._timing_sink is not None:
                        ended = self._clock.monotonic()
                        received = job.received_elapsed_ms / 1000 if job.received_elapsed_ms is not None else started
                        self._timing_sink({"frame_id": job.frame_id, "status": result.status, **result.timings,
                            "queue_ms": round(max(0, started-received)*1000, 3),
                            "model_rpc_ms": round((model_done-started)*1000, 3),
                            "fusion_ms": round((fusion_done-model_done)*1000, 3),
                            "send_validation_ms": round((ended-send_started)*1000, 3),
                            "server_total_ms": round((ended-received)*1000, 3)})
                except Exception as error:
                    if self._diagnostics:
                        self._diagnostics.error("SEND_TIMEOUT" if isinstance(error, (TimeoutError, asyncio.TimeoutError))
                                                else "SEND_FAILED", "send", session_id=self.session_id)
                    break
        finally:
            # 发送失败也可能结束 worker；清掉尚未执行的单槽帧，不能漏算或继续持有图像。
            discarded = await self._slot.close()
            if discarded is not None:
                self.dropped_pending_frames += 1
                if self._diagnostics:
                    self._diagnostics.inc("frames_dropped_stop_pending")
            # 正常停止或发送失败都要通知管理器移除该代次，避免残留活动记录。
            self.state = SessionState.STOPPED
            self._on_stopped(self.session_id, self.generation)
