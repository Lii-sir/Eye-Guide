"""入口的感知装配配置；AI 依赖只在子进程构造模型时加载。"""

from dataclasses import dataclass
import math
import os

from eyeguide.adapters.fake import FakeVisionPipeline
from eyeguide.adapters.vision_pipeline import CompositeVisionPipeline, YoloObstacleDetector
from eyeguide.adapters.paddle_blind_road import BlindRoadConfig, PaddleBlindRoadSegmenter
from eyeguide.adapters.depth_anything import DepthConfig, LocalDepthAnythingEstimator
from eyeguide.domain.risk_fusion import FusionConfig


def warmup_shapes_from_environment():
    try:
        return tuple(tuple(int(value) for value in shape.split("x"))
                     for shape in os.environ.get("EYEGUIDE_MODEL_WARMUP_SHAPES", "640x640,810x1080").split(","))
    except ValueError as error:
        raise ValueError("预热尺寸需为 宽x高,宽x高") from error


def parallel_auxiliary_from_environment(blind_road, depth):
    mode = os.environ.get("EYEGUIDE_PARALLEL_AUXILIARY", "auto").lower()
    if mode not in ("auto", "true", "false"):
        raise ValueError("EYEGUIDE_PARALLEL_AUXILIARY 必须是 auto/true/false")
    eligible = bool(blind_road and depth and blind_road.device == "cpu" and depth.device.startswith("cuda:"))
    if mode == "true" and not eligible:
        raise ValueError("当前并行模式仅支持CPU盲道+CUDA深度；其他组合请用auto/false")
    return eligible and mode != "false"


@dataclass(frozen=True)
class VisionConfig:
    backend: str = "fake"
    weights: str = ""
    device: str = "cpu"
    version: str = "unversioned"
    confidence: float = 0.45
    image_size: int = 320
    blind_road: BlindRoadConfig | None = None
    depth: DepthConfig | None = None
    fusion: FusionConfig | None = None
    warmup: bool = False
    warmup_shapes: tuple = ((640, 640), (810, 1080))
    parallel_auxiliary: bool = False

    def __post_init__(self):
        if self.parallel_auxiliary and not (self.blind_road and self.depth and self.blind_road.device == "cpu"
                and self.depth.device.startswith("cuda:")):
            raise ValueError("同帧并行需要CPU盲道和CUDA深度")
        if not 1 <= len(self.warmup_shapes) <= 2 or any(len(shape) != 2 or not 0 < shape[0] <= 1920
                or not 0 < shape[1] <= 1080 or shape[0]*shape[1] > 1920*1080 for shape in self.warmup_shapes):
            raise ValueError("预热最多两个受限的正向输入尺寸")
        if self.backend not in ("fake", "process-fake", "yolo", "blind-road", "depth"):
            raise ValueError("感知后端必须为 fake、process-fake、yolo、blind-road 或 depth")
        if self.backend == "yolo" and not self.weights:
            raise ValueError("yolo 模式必须显式配置本地权重路径，不回退 Fake")
        if self.backend == "blind-road" and self.blind_road is None:
            raise ValueError("blind-road 模式必须显式配置分割模型")
        if self.backend == "depth" and self.depth is None:
            raise ValueError("depth 模式必须显式配置本地深度模型")
        if (self.blind_road is not None or self.depth is not None) and self.backend in ("fake", "process-fake"):
            raise ValueError("Fake 模式不能混入真实模型，请明确选择真实后端")
        if self.fusion is not None and self.fusion.enabled and self.backend in ("fake", "process-fake"):
            raise ValueError("真实融合不能混入 Fake 后端")
        valid_device = self.device in ("cpu", "mps") or (
            self.device.startswith("cuda:") and self.device[5:].isdigit())
        if (not valid_device or not math.isfinite(self.confidence) or not 0 < self.confidence <= 1
                or self.image_size <= 0 or self.image_size > 1920):
            raise ValueError("模型设备、置信度或输入尺寸配置无效")

    @classmethod
    def from_environment(cls):
        warmup = os.environ.get("EYEGUIDE_MODEL_WARMUP", "true").lower()
        if warmup not in ("true", "false"):
            raise ValueError("EYEGUIDE_MODEL_WARMUP 必须为 true 或 false")
        fusion = FusionConfig.from_environment()
        depth_enabled = os.environ.get("EYEGUIDE_DEPTH_ENABLED", "false").lower()
        if depth_enabled not in ("true", "false"):
            raise ValueError("EYEGUIDE_DEPTH_ENABLED 必须为 true 或 false")
        depth = DepthConfig(os.environ.get("EYEGUIDE_DEPTH_MODEL_DIR", ""),
            device=os.environ.get("EYEGUIDE_DEPTH_DEVICE", "cpu"),
            version=os.environ.get("EYEGUIDE_DEPTH_VERSION", "unversioned"),
            max_input_edge=int(os.environ.get("EYEGUIDE_DEPTH_MAX_INPUT_EDGE", "0"))) if depth_enabled == "true" else None
        enabled = os.environ.get("EYEGUIDE_BLIND_ROAD_ENABLED", "false").lower()
        if enabled not in ("true", "false"):
            raise ValueError("EYEGUIDE_BLIND_ROAD_ENABLED 必须为 true 或 false")
        blind_road = None
        if enabled == "true":
            blind_road = BlindRoadConfig(
                weights=os.environ.get("EYEGUIDE_BLIND_ROAD_WEIGHTS", ""),
                config=os.environ.get("EYEGUIDE_BLIND_ROAD_CONFIG", ""),
                source_root=os.environ.get("EYEGUIDE_PADDLESEG_ROOT", ""),
                device=os.environ.get("EYEGUIDE_BLIND_ROAD_DEVICE", "cpu"),
                version=os.environ.get("EYEGUIDE_BLIND_ROAD_VERSION", "unversioned"),
                roi_top_ratio=float(os.environ.get("EYEGUIDE_BLIND_ROAD_ROI_TOP", ".42")),
                min_confidence=float(os.environ.get("EYEGUIDE_BLIND_ROAD_MIN_CONFIDENCE", ".8")),
                min_area_ratio=float(os.environ.get("EYEGUIDE_BLIND_ROAD_MIN_AREA_RATIO", ".015")),
            )
        return cls(os.environ.get("EYEGUIDE_VISION_BACKEND", "fake"),
                   os.environ.get("EYEGUIDE_YOLO_WEIGHTS", ""),
                   os.environ.get("EYEGUIDE_MODEL_DEVICE", "cpu"),
                   os.environ.get("EYEGUIDE_MODEL_VERSION", "unversioned"),
                   float(os.environ.get("EYEGUIDE_MODEL_CONFIDENCE", "0.45")),
                   int(os.environ.get("EYEGUIDE_MODEL_IMAGE_SIZE", "320")), blind_road, depth,
                   fusion if fusion.enabled else None,
                   warmup == "true", warmup_shapes_from_environment(), parallel_auxiliary_from_environment(blind_road, depth))


def build_worker_pipeline(config: VisionConfig):
    """模块顶层工厂可被 Windows spawn 序列化；每个子进程只调用一次。"""
    if config.backend == "process-fake":
        return FakeVisionPipeline()
    obstacle = YoloObstacleDetector(config.weights, version=config.version, device=config.device,
        confidence_threshold=config.confidence, imgsz=config.image_size) if config.backend == "yolo" else None
    blind_road = PaddleBlindRoadSegmenter(config.blind_road) if config.blind_road is not None else None
    depth = LocalDepthAnythingEstimator(config.depth) if config.depth is not None else None
    return CompositeVisionPipeline(obstacle_detector=obstacle, depth_estimator=depth,
                                   blind_road_segmenter=blind_road, max_concurrency=1,
                                   collect_evidence=bool(config.fusion and config.fusion.enabled),
                                   warmup_shapes=config.warmup_shapes if config.warmup else (),
                                   parallel_auxiliary=config.parallel_auxiliary)
