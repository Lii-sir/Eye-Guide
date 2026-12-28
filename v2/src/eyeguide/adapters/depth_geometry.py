"""相对深度的数值边界与原图 bbox 采样坐标，不引入米制假设。"""

import math


def depth_range_status(low: float, high: float, all_finite: bool) -> str:
    if not all_finite or not math.isfinite(low) or not math.isfinite(high) or low < 0 or high < low:
        return "unavailable"
    if high - low <= 1e-6:
        return "unknown"
    return "ok"


def foot_region(bbox, width: int, height: int):
    if width <= 0 or height <= 0 or len(bbox) != 4 or not all(math.isfinite(v) for v in bbox):
        return None
    left, top, right, bottom = bbox
    if left >= right or top >= bottom:
        return None
    x1, y1 = max(0, math.floor(left * width)), max(0, math.floor(top * height))
    x2, y2 = min(width, math.ceil(right * width)), min(height, math.ceil(bottom * height))
    y1 += int((y2 - y1) * .6)
    return (x1, y1, x2, y2) if x1 < x2 and y1 < y2 else None
