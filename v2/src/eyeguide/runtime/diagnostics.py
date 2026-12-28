"""有界、进程级运行汇总；无用户标签、图片、坐标、令牌或异常原文。"""

import asyncio
from collections import Counter, deque
from contextlib import asynccontextmanager
from datetime import datetime, timezone
import json
import logging
import math
import os
from pathlib import Path
import tempfile
import threading
import time
from uuid import UUID, uuid4

logger = logging.getLogger(__name__)
COUNTERS = frozenset("frames_accepted frames_processed frames_expired frames_failed frames_dropped_replaced "
    "frames_dropped_stop_pending results_suppressed_stop results_suppressed_send results_sent connections_opened connections_closed".split())
REASONS = frozenset("AUTH_REQUIRED AUTH_EXPIRED FORBIDDEN DEVICE_REVOKED NOT_FOUND REVISION_CONFLICT "
    "SESSION_CLOSED CONNECTION_CONFLICT IDEMPOTENCY_CONFLICT BAD_MESSAGE BAD_FRAME FRAME_TOO_LARGE "
    "BUSY INTERNAL_ERROR MODEL_UNAVAILABLE INFERENCE_TIMEOUT WORKER_START_FAILED WORKER_START_TIMEOUT "
    "WORKER_RECOVERY_FAILED WORKER_RESTART_EXHAUSTED CONNECTION_LOST SEND_FAILED SEND_TIMEOUT "
    "IMAGE_VALIDATION_TIMEOUT UPLOAD_RATE_LIMIT IMAGE_QUOTA CONNECTION_QUOTA STORAGE_UNAVAILABLE "
    "DIAGNOSTIC_WRITE_FAILED FINALIZER_FAILED MAP_UNAVAILABLE LOCATION_UNAVAILABLE ROUTE_EXPIRED OTHER".split())
PHASES = frozenset("http stream admission image_validation worker runtime send connection storage diagnostics finalizer".split())
LATENCIES = ("queue_ms", "inference_ms", "server_result_age_ms", "send_ms")
BOUNDS = (50, 100, 250, 500, 1000, 5000)


class RuntimeDiagnostics:
    def __init__(self):
        self.epoch = uuid4().hex
        self.started_at = datetime.now(timezone.utc).isoformat()
        self._started = time.perf_counter()
        self._lock = threading.Lock()
        self._counts = Counter({name: 0 for name in COUNTERS})
        self._errors = Counter()
        self._recent = deque(maxlen=32)
        self._last_logged = {}
        self._latencies = {name: {"count": 0, "sum_ms": 0., "max_ms": 0., "buckets": [0] * 7}
                           for name in LATENCIES}

    def inc(self, name):
        if name not in COUNTERS:
            raise ValueError("未知诊断计数")
        with self._lock:
            self._counts[name] += 1

    def observe(self, name, value):
        if name not in LATENCIES or not math.isfinite(value) or value < 0:
            return
        with self._lock:
            record = self._latencies[name]
            record["count"] += 1
            record["sum_ms"] += value
            record["max_ms"] = max(record["max_ms"], value)
            bucket = next((i for i, limit in enumerate(BOUNDS) if value <= limit), len(BOUNDS))
            record["buckets"][bucket] += 1

    def error(self, code, phase, *, request_id=None, session_id=None, connection_id=None):
        code = code if code in REASONS else "OTHER"
        phase = phase if phase in PHASES else "diagnostics"
        try:
            correlation = str(UUID(str(request_id))) if request_id else str(uuid4())
        except ValueError:
            correlation = str(uuid4())
        event = {"event": "eyeguide.failure", "code": code, "phase": phase,
                 "at": datetime.now(timezone.utc).isoformat(), "request_id": correlation}
        # 关联值只收 UUID；不把路由、任意输入或异常文本带入日志。
        for key, value in (("session_id", session_id), ("connection_id", connection_id)):
            if value is not None:
                try:
                    event[key] = str(UUID(str(value)))
                except ValueError:
                    pass
        with self._lock:
            self._errors[code] += 1
            self._recent.append(event)
            now = time.perf_counter()
            emit = now - self._last_logged.get(code, -math.inf) >= 5
            if emit:
                self._last_logged[code] = now
        # 同原因最多每5秒一条日志；精确计数和最近32条仍保留，防止异常流刷盘。
        if emit:
            logger.warning(json.dumps(event, ensure_ascii=False))

    def snapshot(self):
        with self._lock:
            latencies = {name: {"count": row["count"],
                "mean_ms": round(row["sum_ms"] / row["count"], 3) if row["count"] else None,
                "max_ms": round(row["max_ms"], 3) if row["count"] else None,
                "bucket_counts": dict(zip([str(limit) for limit in BOUNDS] + ["over_5000"], row["buckets"]))}
                for name, row in self._latencies.items()}
            return {"schema_version": 1, "scope": "one_process_since_start", "epoch": self.epoch,
                "started_at": self.started_at, "generated_at": datetime.now(timezone.utc).isoformat(),
                "uptime_seconds": round(time.perf_counter() - self._started, 3),
                "counters": dict(self._counts), "errors_by_reason": dict(self._errors),
                "latencies": latencies, "recent_failures": list(self._recent),
                "client_capture_to_result_ms": "not_observed_by_server"}


def write_snapshot(path, value):
    """原子替换一个小快照；POSIX 临时文件0600，Windows继承运维目录ACL。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=".eyeguide-diagnostics-", delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(value, stream, ensure_ascii=False, allow_nan=False)
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


@asynccontextmanager
async def publish_snapshots(path, snapshot, diagnostics):
    if path is None:
        yield
        return
    stop = asyncio.Event()

    async def publish():
        try:
            value = await snapshot()  # 同事件循环读取运行时；数据库/磁盘操作移出循环。
            await asyncio.to_thread(write_snapshot, path, value)
        except (OSError, ValueError):
            diagnostics.error("DIAGNOSTIC_WRITE_FAILED", "diagnostics")

    async def loop():
        while not stop.is_set():
            await publish()
            try:
                await asyncio.wait_for(stop.wait(), 5)
            except asyncio.TimeoutError:
                pass

    task = asyncio.create_task(loop(), name="diagnostic-snapshot")
    try:
        yield
    finally:
        stop.set()
        await task  # 不取消仍在写盘的线程，避免旧快照覆盖最终状态。
        await publish()
