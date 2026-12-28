"""仅在单帧捕获期间记录本进程阶段时间；线程/协程上下文隔离。"""

from contextlib import contextmanager
from contextvars import ContextVar
import time

_timing = ContextVar("inference_timing", default=None)


def mark(name, started):
    values = _timing.get()
    if values is not None:
        values[name] = round((time.perf_counter() - started) * 1000, 3)


@contextmanager
def capture():
    values = {}
    token = _timing.set(values)
    try:
        yield values
    finally:
        _timing.reset(token)
