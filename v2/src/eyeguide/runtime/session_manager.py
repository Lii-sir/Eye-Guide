"""进程内的原型会话登记；代次用于区分运行实例，不是访问凭据。"""

from __future__ import annotations

from collections.abc import Callable
from collections import deque

from eyeguide.ports.clock import Clock
from eyeguide.ports.vision import SessionPostProcessor, VisionPipeline
from eyeguide.ports.inference import FrameInference
from eyeguide.runtime.session_runtime import ErrorFormatter, ResultFormatter, SendMessage, SessionRuntime


class SessionManager:
    """统一创建和清理会话；真正的用户/设备归属验证由上层业务服务负责。"""

    def __init__(
        self,
        pipeline_factory: Callable[[], VisionPipeline] | None,
        clock: Clock,
        post_processor_factory: Callable[[], SessionPostProcessor] | None = None,
        *, inference_worker: FrameInference | None = None,
    ) -> None:
        self._pipeline_factory = pipeline_factory
        if pipeline_factory is None and inference_worker is None:
            raise ValueError("必须配置感知管道或推理工作器")
        self.inference_worker = inference_worker
        self._post_processor_factory = post_processor_factory
        self._clock = clock
        self._generation = 0
        self._sessions: dict[int, SessionRuntime] = {}
        self.frame_timings = deque(maxlen=64)
        self.diagnostics = None

    def create(
        self,
        session_id: str,
        send: SendMessage,
        *,
        format_result: ResultFormatter | None = None,
        format_error: ErrorFormatter | None = None,
        user_id: str | None = None,
        result_ttl_ms: float | None = None,
    ) -> SessionRuntime:
        # 每次创建分配独立代次和每会话后处理器；不把上一条连接的运行状态交给新连接。
        self._generation += 1
        post_processor = self._post_processor_factory() if self._post_processor_factory is not None else None
        runtime = SessionRuntime(
            session_id,
            self._generation,
            self._pipeline_factory() if self._pipeline_factory is not None else None,
            self._clock,
            send,
            self._on_stopped,
            post_processor=post_processor,
            format_result=format_result,
            format_error=format_error,
            inference_worker=self.inference_worker,
            user_id=user_id or session_id,
            result_ttl_ms=result_ttl_ms,
            timing_sink=self.frame_timings.append,
            diagnostics=self.diagnostics,
        )
        self._sessions[runtime.generation] = runtime
        return runtime

    def _on_stopped(self, session_id: str, generation: int) -> None:
        # 只清理匹配实例，避免旧任务的结束回调影响其他代次。
        runtime = self._sessions.get(generation)
        if runtime is not None and runtime.session_id == session_id:
            del self._sessions[generation]

    @property
    def active_count(self) -> int:
        """统计尚未释放的运行实例，因此也包含正在停止的会话。"""
        return len(self._sessions)

    def diagnostic_snapshot(self):
        runtimes = list(self._sessions.values())
        return {"active_or_stopping": len(runtimes),
                "pending_frames": sum(runtime.pending_count for runtime in runtimes),
                "stopping": sum(runtime.state.value == "stopping" for runtime in runtimes)}
