"""掩码坐标恢复和保守观测；仅依赖 Pillow，允许基础环境验证。"""

from io import BytesIO

from PIL import Image

from eyeguide.adapters.depth_geometry import foot_region
from eyeguide.domain.session import BlindRoadAssessment, BlindRoadRegion, SegmentationMask


def restore_roi_mask(mask: Image.Image, width: int, height: int, roi_top: int) -> Image.Image:
    if width <= 0 or height <= 0 or not 0 <= roi_top < height:
        raise ValueError("ROI 尺寸无效")
    full = Image.new("L", (width, height), 0)
    with mask.convert("L").resize((width, height - roi_top), Image.Resampling.NEAREST) as roi:
        full.paste(roi, (0, roi_top))
    return full


def observe_mask(mask: Image.Image, *, roi_top: int, foreground_confidence: float,
                 background_confidence: float, raw_foreground: bool, min_confidence: float,
                 min_area_ratio: float, include_mask: bool, detections=()) -> BlindRoadAssessment:
    road_pixels = sum(mask.histogram()[1:])
    area = road_pixels / (mask.width * mask.height)
    if area >= min_area_ratio and foreground_confidence >= min_confidence:
        status = "detected"
    elif not raw_foreground and background_confidence >= min_confidence:
        status = "not_detected"
    else:
        status = "unavailable"
    evidence = None
    if include_mask:
        output = BytesIO()
        mask.save(output, format="PNG")
        evidence = SegmentationMask(output.getvalue(), mask.width, mask.height, roi_top, area, foreground_confidence)
    # 可见区域不等于行走方向或可通行区域；本阶段不从分割猜测占用或导航指令。
    regions = []
    for index, detection in enumerate(detections[:100]):
        roi = foot_region(detection.bbox, mask.width, mask.height)
        overlap = 0
        box_area = 1
        if roi is not None:
            x1, y1, x2, y2 = roi
            with mask.crop(roi) as crop:
                overlap = sum(crop.histogram()[1:])
            box_area = (x2 - x1) * (y2 - y1)
        regions.append(BlindRoadRegion(index, overlap / box_area, overlap / road_pixels if road_pixels else 0.0))
    return BlindRoadAssessment(status, "unknown", None, evidence, mask.width, mask.height, tuple(regions))
