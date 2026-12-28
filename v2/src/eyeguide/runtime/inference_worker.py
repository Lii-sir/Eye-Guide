"""单一受控推理进程：用户轮转、独占 IPC、硬超时后确认退出再恢复。"""

import asyncio
from collections import OrderedDict, deque
from contextlib import asynccontextmanager
from dataclasses import dataclass
import logging
import math
import multiprocessing
from multiprocessing.connection import wait as wait_handles
import os
import threading
import time
from uuid import uuid4

from eyeguide.domain.session import DepthAssessment, FrameJob, VisionResult
from eyeguide.ports.inference import InferenceStopped


logger = logging.getLogger(__name__)
CAPABILITIES = {"obstacles": False, "depth": False, "blind_road": False}


@dataclass(frozen=True)
class WorkerPolicy:
    start_timeout: float = 30.0
    inference_timeout: float = 5.0
    restart_delay: float = 1.0
    max_restarts: int = 2
    max_sessions: int = 2
    max_frame_bytes: int = 1_500_000
    shutdown_timeout: float = 2.0
    check_interval: float = 1.0

    def __post_init__(self):
        for value in (self.start_timeout, self.inference_timeout, self.restart_delay, self.shutdown_timeout, self.check_interval):
            if not math.isfinite(value) or value <= 0:
                raise ValueError("工作器期限和重启间隔必须为有限正数")
        if self.max_restarts < 0 or self.max_sessions <= 0 or self.max_frame_bytes <= 0:
            raise ValueError("工作器配额配置无效")

    @classmethod
    def from_environment(cls, *, max_sessions: int, max_frame_bytes: int):
        return cls(start_timeout=float(os.environ.get("EYEGUIDE_MODEL_START_TIMEOUT_SECONDS", "30")),
                   inference_timeout=float(os.environ.get("EYEGUIDE_INFERENCE_TIMEOUT_SECONDS", "5")),
                   restart_delay=float(os.environ.get("EYEGUIDE_WORKER_RESTART_DELAY_SECONDS", "1")),
                   max_restarts=int(os.environ.get("EYEGUIDE_WORKER_MAX_RESTARTS", "2")),
                   max_sessions=max_sessions, max_frame_bytes=max_frame_bytes,
                   check_interval=float(os.environ.get("EYEGUIDE_WORKER_CHECK_INTERVAL_SECONDS", "1")))


def _exit_with_parent(sentinel):
    # 等待启动者的系统句柄，不按PID猜测或轮询其他进程。父进程异常退出时只结束自己。
    wait_handles([sentinel])
    os._exit(74)


def _worker_main(connection, factory, backend):
    """spawn 子进程中加载模型；不读取数据库、WebSocket、令牌或用户偏好。"""
    pipeline = None
    parent = multiprocessing.parent_process()
    if parent is not None:
        threading.Thread(target=_exit_with_parent, args=(parent.sentinel,), daemon=True,
                         name="inference-parent-watch").start()
    try:
        started = time.perf_counter()
        pipeline = factory()
        initialization_ms = (time.perf_counter() - started) * 1000
        connection.send(("warming", initialization_ms))
        started = time.perf_counter()
        warmup = getattr(pipeline, "warmup", lambda: {})()
        startup = {"initialization_ms": round(initialization_ms, 2),
                   "warmup_ms": round((time.perf_counter() - started) * 1000, 2), "shapes": warmup,
                   "execution_mode": getattr(pipeline, "execution_mode", "serial")}
        caps = getattr(pipeline, "capabilities_snapshot", lambda: dict(CAPABILITIES))()
        versions = getattr(pipeline, "model_versions_snapshot", lambda: {"backend": backend})()
        details = getattr(pipeline, "model_status_snapshot", lambda: {})()
        connection.send(("ready", caps, versions, details, startup))
        while True:
            request = connection.recv()
            if request is None:
                break
            identity, image_bytes = request
            try:
                result = pipeline.analyze(image_bytes)
                connection.send(("result", identity, result))
            except Exception as error:
                connection.send(("error", identity, type(error).__name__))
    except (EOFError, OSError):
        pass
    except Exception as error:
        try:
            connection.send(("startup_failed", type(error).__name__))
        except (EOFError, OSError):
            pass
    finally:
        try:
            if pipeline is not None:
                getattr(pipeline, "close", lambda: None)()
        finally:
            connection.close()


def _dispose_process(process, connection, timeout):
    if process.is_alive():
        process.terminate()
    process.join(timeout)
    if process.is_alive():
        process.kill()
        process.join(timeout)
    if process.is_alive():
        return False
    connection.close()
    process.close()
    return True


class ProcessVisionWorker:
    def __init__(self, factory, policy: WorkerPolicy, *, backend: str = "real"):
        self.policy = policy
        self.backend = backend
        self.detail = "not_started"
        self.restarts = 0
        self.generation = 0
        self.startup_timings = {}
        self.diagnostics = None
        self._recovery_task = None
        self._monitor_task = None
        self._factory = factory
        self._process = None
        self._connection = None
        self._rpc_lock = asyncio.Lock()
        self._closed = False
        self._disabled = False
        self._retry_at = 0.0
        self._caps = dict(CAPABILITIES)
        self._versions = {"backend": backend}
        self._busy = False
        self._current_key: str | None = None
        self._last_user: str | None = None
        self._users: OrderedDict[str, deque] = OrderedDict()
        self._tickets: dict[str, asyncio.Future] = {}

    @property
    def pid(self):
        return self._process.pid if self._process is not None else None

    @property
    def is_ready(self):
        try:
            alive = self._process is not None and self._process.is_alive()
        except ValueError:
            alive = False
        if not alive and self.detail == "ready" and not self._closed:
            self.detail = "runtime_unavailable"
            self._caps = dict(CAPABILITIES)
            self._report_failure("MODEL_UNAVAILABLE")
        return not self._closed and not self._disabled and self.detail == "ready" and alive

    def request_recovery(self):
        if self._closed or self._disabled or self.detail != "runtime_unavailable":
            return
        if self._recovery_task is not None and not self._recovery_task.done():
            return

        async def recover():
            await asyncio.sleep(max(0, self._retry_at - asyncio.get_running_loop().time()))
            async with self._rpc_lock:
                if self._closed or self._disabled:
                    return
                if self._process is not None:
                    if self._process.is_alive():
                        return
                    await self._retire()
                if self.restarts >= self.policy.max_restarts:
                    # 即使预算耗尽，也先回收已退出进程和IPC句柄，再进入不可用终态。
                    self.detail = "restart_exhausted"
                    self._disabled = True
                    self._report_failure("WORKER_RESTART_EXHAUSTED")
                    return
                self.restarts += 1
                try:
                    await self._launch()
                except Exception as error:
                    await self._retire()
                    self.detail = "runtime_unavailable"
                    self._retry_at = asyncio.get_running_loop().time() + self.policy.restart_delay
                    logger.warning("工作器后台恢复失败：%s", type(error).__name__)
                    self._report_failure("WORKER_RECOVERY_FAILED")
        self._recovery_task = asyncio.create_task(recover(), name="inference-recovery")

    async def _monitor(self):
        # 没有新帧/新连接也观察退出并恢复；复用同一RPC锁和既有整生命周期重启预算。
        while not self._closed:
            await asyncio.sleep(self.policy.check_interval)
            if not self.is_ready:
                self.request_recovery()

    def capabilities_snapshot(self):
        return dict(self._caps)

    def diagnostic_snapshot(self):
        return {"ready": self.is_ready, "state": self.detail, "backend": self.backend,
                "execution_mode": self.startup_timings.get("execution_mode", "not_loaded"),
                "restarts": self.restarts, "restart_budget": self.policy.max_restarts, "generation": self.generation,
                "in_flight": int(self._busy), "waiting_sessions": max(0, len(self._tickets) - int(self._busy)),
                "capabilities": self.capabilities_snapshot()}

    def _report_failure(self, code):
        if self.diagnostics:
            self.diagnostics.error(code, "worker")

    def model_versions_snapshot(self):
        return dict(self._versions)

    def _grant_next(self):
        if self._busy or self._closed or not self._users:
            return
        # 一用户可有多会话；已服务的用户放后面，不能靠多连接连续抢占。
        while self._users:
            if self._last_user in self._users and len(self._users) > 1:
                self._users.move_to_end(self._last_user)
            user_id, queue = self._users.popitem(last=False)
            key, future = queue.popleft()
            if queue:
                self._users[user_id] = queue
            if future.done():
                continue
            self._busy = True
            self._current_key = key
            self._last_user = user_id
            future.set_result(None)
            return

    @asynccontextmanager
    async def turn(self, key: str, user_id: str):
        if self._closed:
            raise InferenceStopped()
        if key in self._tickets or len(self._tickets) >= self.policy.max_sessions:
            raise RuntimeError("推理会话配额已满或重复占用")
        future = asyncio.get_running_loop().create_future()
        self._tickets[key] = future
        self._users.setdefault(user_id, deque()).append((key, future))
        self._grant_next()
        acquired = False
        try:
            await future
            acquired = True
            yield
        finally:
            self._tickets.pop(key, None)
            # 等待中被取消时也删除登记，但不能释放其他会话的实际执行占用。
            for user, queue in list(self._users.items()):
                kept = deque((k, f) for k, f in queue if k != key)
                if kept:
                    self._users[user] = kept
                else:
                    del self._users[user]
            if acquired or (future.done() and not future.cancelled() and future.exception() is None):
                self._busy = False
                self._current_key = None
            self._grant_next()

    def cancel_waiting(self, key: str):
        future = self._tickets.get(key)
        if future is not None and not future.done():
            # 撤销等待资格即可；正在进程内执行的任务仍需等结果或终止进程。
            future.set_exception(InferenceStopped())
            for user, queue in list(self._users.items()):
                self._users[user] = deque((k, f) for k, f in queue if k != key)
                if not self._users[user]:
                    del self._users[user]

    async def _retire(self):
        if self._process is None:
            return
        process, connection = self._process, self._connection
        stopped = await asyncio.to_thread(_dispose_process, process, connection, self.policy.shutdown_timeout)
        if not stopped:
            self._disabled = True
            self.detail = "termination_failed"
            logger.error("推理进程未确认退出，禁止启动替代进程")
            # 不把不可终止的执行伪报为完成：保留原任务和会话占用，停机等待会明确超时。
            while process.is_alive():
                await asyncio.sleep(0.1)
            await asyncio.to_thread(_dispose_process, process, connection, self.policy.shutdown_timeout)
        self._process = None
        self._connection = None

    async def _io(self, action, timeout):
        task = asyncio.create_task(asyncio.to_thread(action), name="inference-ipc")
        try:
            return await asyncio.wait_for(asyncio.shield(task), timeout)
        except BaseException:
            # 包括 send/recv 挂起和调用方取消；先确认子进程退出，再收回 IPC 线程。
            await self._retire()
            try:
                await asyncio.wait_for(asyncio.shield(task), self.policy.shutdown_timeout)
            except (Exception, asyncio.CancelledError):
                if not task.done():
                    self._disabled = True
                    raise RuntimeError("推理 IPC 未完成，不能复用工作器")
            raise

    async def _launch(self):
        self.detail = "loading"
        logger.info("推理工作器加载中，尚未就绪")
        self._caps = dict(CAPABILITIES)
        context = multiprocessing.get_context("spawn")
        parent, child = context.Pipe()
        process = context.Process(target=_worker_main, args=(child, self._factory, self.backend), daemon=True)
        try:
            process.start()
        except Exception:
            parent.close()
            child.close()
            raise
        child.close()
        self._process, self._connection = process, parent
        self.generation += 1
        deadline = asyncio.get_running_loop().time() + self.policy.start_timeout
        while True:
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                await self._retire()
                raise TimeoutError("加载或预热超时")
            message = await self._io(parent.recv, remaining)
            if message[0] != "warming":
                break
            self.detail = "warming"
            logger.info("模型加载完成，预热中，尚未就绪")
        if message[0] != "ready":
            raise RuntimeError("模型初始化失败")
        _, caps, versions, details, self.startup_timings = message
        self._caps = {name: bool(caps.get(name, False)) for name in CAPABILITIES}
        self._versions = {**versions, "backend": self.backend}
        perception_available = any(self._caps.values())
        self.detail = "ready" if self.backend == "fake" or perception_available else "models_unavailable"
        if self.detail != "ready":
            self._report_failure("MODEL_UNAVAILABLE")
            logger.warning("感知模型不可用：%s", details)
            # 加载失败可能留下部分模型内存；退出整个进程，修复配置后需显式重启服务。
            self._disabled = True
            await self._retire()
        else:
            logger.info("推理工作器已加载：backend=%s capabilities=%s versions=%s", self.backend, self._caps, self._versions)

    async def start(self):
        async with self._rpc_lock:
            if self._closed or self._process is not None or self._disabled:
                return
            try:
                await self._launch()
            except Exception as error:
                self._disabled = True
                self._caps = dict(CAPABILITIES)
                timed_out = isinstance(error, (TimeoutError, asyncio.TimeoutError))
                self.detail = "startup_timeout" if timed_out else "startup_failed"
                self._report_failure("WORKER_START_TIMEOUT" if timed_out else "WORKER_START_FAILED")
                await self._retire()
                logger.warning("推理工作器启动失败：%s", type(error).__name__)
            if not self._disabled and self._monitor_task is None:
                self._monitor_task = asyncio.create_task(self._monitor(), name="inference-health-watch")

    def _unavailable(self):
        return VisionResult("unknown", "实时感知不可用", status="unavailable",
                            capabilities=self.capabilities_snapshot(), model_versions=self.model_versions_snapshot(),
                            depth=DepthAssessment() if "depth" in self._versions else None)

    async def infer(self, key: str, job: FrameJob) -> VisionResult:
        if self._current_key != key:
            raise RuntimeError("推理必须持有该会话的执行资格")
        if not job.image_bytes or len(job.image_bytes) > self.policy.max_frame_bytes:
            raise ValueError("推理图像超出字节边界")
        async with self._rpc_lock:
            if self._closed or self._disabled:
                return self._unavailable()
            loop = asyncio.get_running_loop()
            if self._process is None:
                if self.restarts >= self.policy.max_restarts:
                    self.detail = "restart_exhausted"
                    self._disabled = True
                    self._report_failure("WORKER_RESTART_EXHAUSTED")
                    logger.warning("推理工作器重启预算已耗尽，需人工检查并重启服务")
                    return self._unavailable()
                if loop.time() < self._retry_at:
                    return self._unavailable()
                self.restarts += 1
            try:
                if self._process is None:
                    await self._launch()
                if self._disabled or self._process is None:
                    return self._unavailable()
                identity = (uuid4().hex, key, job.frame_id, job.seq)
                connection = self._connection

                def exchange():
                    connection.send((identity, job.image_bytes))
                    return connection.recv()

                message = await self._io(exchange, self.policy.inference_timeout)
                if message[0] != "result" or message[1] != identity or not isinstance(message[2], VisionResult):
                    raise RuntimeError("工作器失败或返回结果标识不匹配")
                result = message[2]
                self._caps = {name: bool(result.capabilities.get(name, False)) for name in CAPABILITIES}
                self.detail = "model_runtime_unavailable" if result.status == "unavailable" else "ready"
                if result.status == "unavailable":
                    self._report_failure("MODEL_UNAVAILABLE")
                    await self._retire()
                    self.detail = "runtime_unavailable"
                    self._retry_at = loop.time() + self.policy.restart_delay
                return result
            except Exception as error:
                self._report_failure("INFERENCE_TIMEOUT" if isinstance(error, (TimeoutError, asyncio.TimeoutError)) else "MODEL_UNAVAILABLE")
                self._caps = dict(CAPABILITIES)
                self.detail = "runtime_unavailable"
                await self._retire()
                self._retry_at = loop.time() + self.policy.restart_delay
                logger.warning("推理工作器中断，已确认退出：%s", type(error).__name__)
                return self._unavailable()

    async def close(self):
        self._closed = True
        if self._monitor_task is not None:
            self._monitor_task.cancel()
            await asyncio.gather(self._monitor_task, return_exceptions=True)
        if self._recovery_task is not None:
            self._recovery_task.cancel()
            await asyncio.gather(self._recovery_task, return_exceptions=True)
        for key in list(self._tickets):
            self.cancel_waiting(key)
        # 停机不再等待一次完整推理；终止会唤醒正在 recv 的实际调用。
        if self._process is not None:
            try:
                self._process.terminate()
            except (OSError, ValueError):
                pass
        await asyncio.wait_for(self._rpc_lock.acquire(), self.policy.shutdown_timeout * 3)
        try:
            await self._retire()
            self._caps = dict(CAPABILITIES)
            self.detail = "closed"
        finally:
            self._rpc_lock.release()
