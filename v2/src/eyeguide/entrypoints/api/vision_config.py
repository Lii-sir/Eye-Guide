"""入口的感知装配配置；AI 依赖只在子进程构造模型时加载。"""

from dataclasses import dataclass
import math
import os

from eyeguide.adapters.fake import FakeVisionPipeline
from eyeguide.adapters.vision_pipeline import CompositeVisionPipeline, YoloObstacleDetector


@dataclass(frozen=True)
class VisionConfig:
    backend: str = "fake"
    weights: str = ""
    device: str = "cpu"
    version: str = "unversioned"
    confidence: float = 0.45
    image_size: int = 320

    def __post_init__(self):
        if self.backend not in ("fake", "process-fake", "yolo"):
            raise ValueError("感知后端必须为 fake、process-fake 或 yolo")
        if self.backend == "yolo" and not self.weights:
            raise ValueError("yolo 模式必须显式配置本地权重路径，不回退 Fake")
        valid_device = self.device in ("cpu", "mps") or (
            self.device.startswith("cuda:") and self.device[5:].isdigit())
        if (not valid_device or not math.isfinite(self.confidence) or not 0 < self.confidence <= 1
                or self.image_size <= 0 or self.image_size > 1920):
            raise ValueError("模型设备、置信度或输入尺寸配置无效")

    @classmethod
    def from_environment(cls):
        return cls(os.environ.get("EYEGUIDE_VISION_BACKEND", "fake"),
                   os.environ.get("EYEGUIDE_YOLO_WEIGHTS", ""),
                   os.environ.get("EYEGUIDE_MODEL_DEVICE", "cpu"),
                   os.environ.get("EYEGUIDE_MODEL_VERSION", "unversioned"),
                   float(os.environ.get("EYEGUIDE_MODEL_CONFIDENCE", "0.45")),
                   int(os.environ.get("EYEGUIDE_MODEL_IMAGE_SIZE", "320")))


def build_worker_pipeline(config: VisionConfig):
    """模块顶层工厂可被 Windows spawn 序列化；每个子进程只调用一次。"""
    if config.backend == "process-fake":
        return FakeVisionPipeline()
    return CompositeVisionPipeline(obstacle_detector=YoloObstacleDetector(
        config.weights, version=config.version, device=config.device,
        confidence_threshold=config.confidence, imgsz=config.image_size,
    ), max_concurrency=1)
