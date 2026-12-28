"""仅在单帧捕获期间记录本进程阶段时间；线程/协程上下文隔离。"""

from contextlib import contextmanager
from contextvars import ContextVar
import time

_timing = ContextVar("inference_timing", default=None)


def mark(name, started):
    values = _timing.get()
    if values is not None:
        values[name] = round((time.perf_counter() - started) * 1000, 3)


def note(name, value):
    """记录本帧实际输入/输出尺寸，供本地对照，不进入公网结果契约。"""
    values = _timing.get()
    if values is not None:
        values[name] = value


def merge(values):
    """子线程先独立收集阶段计时，join后仅由当前帧主线程合并。"""
    current = _timing.get()
    if current is not None:
        current.update(values)


@contextmanager
def capture():
    values = {}
    token = _timing.set(values)
    try:
        yield values
    finally:
        _timing.reset(token)
