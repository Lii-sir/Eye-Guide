"""相对深度的数值边界与原图 bbox 采样坐标，不引入米制假设。"""

import math


def depth_size_override(width: int, height: int, max_edge: int):
    """仅在显式限制时缩小 DPT 输入；整图缩放，不裁切，输出仍映射回原图。

    本地已核实的 DPT 配置为 518、保持比例、14 的倍数。默认尺寸选择
    与该处理器一致；限制足够大时不覆盖处理器，避免无意义改变预处理。
    """
    if not max_edge:
        return None
    scale_width, scale_height = 518 / width, 518 / height
    scale = scale_width if abs(1 - scale_width) < abs(1 - scale_height) else scale_height
    normal = tuple(round(size * scale / 14) * 14 for size in (width, height))
    if max(normal) <= max_edge:
        return None
    scale = max_edge / max(width, height)
    target = tuple(max(14, round(size * scale / 14) * 14) for size in (width, height))
    return {"width": target[0], "height": target[1]}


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
