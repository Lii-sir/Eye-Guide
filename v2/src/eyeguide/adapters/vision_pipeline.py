"""P3 受控推理组合管道与可选 YOLO 适配器：支持能力降级、模型版本登记与并发配额。"""

from __future__ import annotations

from dataclasses import dataclass, replace
from concurrent.futures import ThreadPoolExecutor
import time
from pathlib import Path
import threading
from io import BytesIO
from typing import Protocol

from eyeguide.domain.risk_policy import direction_from_bbox
from eyeguide.domain.session import BlindRoadAssessment, DepthAssessment, DetectedObject, VisionResult
from eyeguide.runtime.inference_timing import capture, mark, merge, note


@dataclass(frozen=True, slots=True)
class ModelInfo:
    name: str
    version: str
    available: bool
    detail: str = ""


class ObstacleDetector(Protocol):
    @property
    def model_info(self) -> ModelInfo: ...

    def detect(self, image_bytes: bytes) -> list[DetectedObject]: ...


class DepthEstimator(Protocol):
    @property
    def model_info(self) -> ModelInfo: ...

    def estimate(self, image_bytes: bytes, detections: list[DetectedObject]) -> DepthAssessment: ...

    def estimate_distances(
        self, image_bytes: bytes, detections: list[DetectedObject]
    ) -> list[DetectedObject]: ...


class BlindRoadSegmenter(Protocol):
    @property
    def model_info(self) -> ModelInfo: ...

    def segment(self, image_bytes: bytes) -> BlindRoadAssessment: ...


class CompositeVisionPipeline:
    """共享模型、有界并发的组合执行器；不保存跨帧证据。"""

    def __init__(
        self,
        *,
        obstacle_detector: ObstacleDetector | None = None,
        depth_estimator: DepthEstimator | None = None,
        blind_road_segmenter: BlindRoadSegmenter | None = None,
        max_concurrency: int = 2,
        acquire_timeout_s: float = 0.25,
        collect_evidence: bool = False,
        warmup_shapes: tuple = (),
        parallel_auxiliary: bool = False,
    ) -> None:
        self._obstacle = obstacle_detector
        self._depth = depth_estimator
        self._blind_road = blind_road_segmenter
        self._semaphore = threading.BoundedSemaphore(max(1, max_concurrency))
        self._acquire_timeout_s = acquire_timeout_s
        self._collect_evidence = collect_evidence
        self._warmup_shapes = warmup_shapes
        self.execution_mode = "serial"
        self._executor = None
        self._closed = False
        if parallel_auxiliary:
            if (max_concurrency != 1 or depth_estimator is None or blind_road_segmenter is None
                    or depth_estimator is blind_road_segmenter
                    or not getattr(depth_estimator, "supports_background_inference", False)):
                raise ValueError("同帧并行需要单帧执行、独立盲道模型及支持后台推理的深度适配器")
            # 不额外排帧：同一RPC内只有一个深度任务，盲道仍在原主线程运行。
            self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="frame-depth")
            self.execution_mode = "same_frame_cpu_gpu_parallel"

    def close(self):
        self._closed = True
        if self._executor is not None:
            self._executor.shutdown(wait=True, cancel_futures=True)
            self._executor = None

    def _depth_in_background(self, image_bytes, detections):
        with capture() as timings:
            started = time.perf_counter()
            result = self._depth.estimate(image_bytes, detections)
            mark("depth_total_ms", started)
            return result, dict(timings)

    def warmup(self):
        if not self._warmup_shapes:
            return {}
        from PIL import Image
        result = {}
        for width, height in self._warmup_shapes:
            output = BytesIO()
            with Image.new("RGB", (width, height), (112, 112, 112)) as image:
                image.save(output, format="JPEG")
            started = time.perf_counter()
            observed = self.analyze(output.getvalue())
            expected = {name for name, model in (("obstacles", self._obstacle), ("depth", self._depth),
                        ("blind_road", self._blind_road)) if model is not None}
            if (observed.status == "unavailable" or not all(observed.capabilities.get(name) for name in expected)
                    or not all(model.model_info.available for model in
                    (self._obstacle, self._depth, self._blind_road) if model is not None)):
                raise RuntimeError("模型预热失败")
            result[f"{width}x{height}_ms"] = round((time.perf_counter() - started) * 1000, 2)
        return result

    def capabilities_snapshot(self) -> dict[str, bool]:
        return {
            "obstacles": self._obstacle is not None and self._obstacle.model_info.available,
            "depth": self._depth is not None and self._depth.model_info.available,
            "blind_road": self._blind_road is not None and self._blind_road.model_info.available,
        }

    def model_versions_snapshot(self) -> dict[str, str]:
        versions: dict[str, str] = {"backend": "real"}
        if self._obstacle is not None:
            versions["obstacles"] = f"{self._obstacle.model_info.name}:{self._obstacle.model_info.version}"
        if self._depth is not None:
            versions["depth"] = f"{self._depth.model_info.name}:{self._depth.model_info.version}"
        if self._blind_road is not None:
            versions["blind_road"] = f"{self._blind_road.model_info.name}:{self._blind_road.model_info.version}"
        return versions

    def model_status_snapshot(self) -> dict[str, str]:
        return {name: model.model_info.detail for name, model in (
            ("obstacles", self._obstacle), ("depth", self._depth), ("blind_road", self._blind_road)
        ) if model is not None}

    def analyze(self, image_bytes: bytes) -> VisionResult:
        if self._closed:
            raise RuntimeError("推理管道已关闭")
        started = time.perf_counter()
        with capture() as timings:
            result = self._analyze(image_bytes)
            mark("pipeline_total_ms", started)
            return replace(result, timings=dict(timings))

    def _analyze(self, image_bytes: bytes) -> VisionResult:
        caps = self.capabilities_snapshot()
        versions = self.model_versions_snapshot()
        frame_size = None
        if self._collect_evidence:
            from PIL import Image
            with Image.open(BytesIO(image_bytes)) as image:
                frame_size = image.size

        if not any(caps.values()):
            return VisionResult(
                hazard_level="unknown",
                hazard_summary="感知模型均不可用",
                status="unavailable",
                capabilities=caps,
                model_versions=versions,
                source="cloud",
                depth=DepthAssessment() if self._depth is not None else None,
                frame_size=frame_size,
            )

        acquired = self._semaphore.acquire(timeout=self._acquire_timeout_s)
        if not acquired:
            return VisionResult(
                hazard_level="unknown",
                hazard_summary="推理资源繁忙，本帧跳过",
                status="unavailable",
                capabilities=caps,
                model_versions=versions,
                source="cloud",
                depth=DepthAssessment() if self._depth is not None else None,
                frame_size=frame_size,
            )

        try:
            detections: list[DetectedObject] = []
            runtime_caps = dict(caps)

            if self._obstacle is not None and runtime_caps["obstacles"]:
                try:
                    detections = self._obstacle.detect(image_bytes)
                except Exception:
                    runtime_caps["obstacles"] = False

            depth = DepthAssessment() if self._depth is not None else None
            depth_future = None
            auxiliary_started = time.perf_counter()
            if self._executor is not None and runtime_caps["depth"] and runtime_caps["blind_road"]:
                depth_future = self._executor.submit(self._depth_in_background, image_bytes, tuple(detections))
            note("auxiliary_parallel", int(depth_future is not None))
            if depth_future is None and self._depth is not None and runtime_caps["depth"]:
                started = time.perf_counter()
                try:
                    if hasattr(self._depth, "estimate"):
                        depth = self._depth.estimate(image_bytes, detections)
                        runtime_caps["depth"] = depth.status != "unavailable"
                    elif detections:
                        detections = self._depth.estimate_distances(image_bytes, detections)
                except Exception:
                    runtime_caps["depth"] = False
                finally:
                    mark("depth_total_ms", started)

            blind_road = BlindRoadAssessment(status="unavailable", direction="unknown", blocked=None)
            if self._blind_road is not None and runtime_caps["blind_road"]:
                try:
                    if self._collect_evidence and hasattr(self._blind_road, "segment_with_detections"):
                        blind_road = self._blind_road.segment_with_detections(image_bytes, detections)
                    else:
                        blind_road = self._blind_road.segment(image_bytes)
                except Exception:
                    runtime_caps["blind_road"] = False
                    blind_road = BlindRoadAssessment(status="unavailable", direction="unknown", blocked=None)

            if depth_future is not None:
                started = time.perf_counter()
                try:
                    depth, timings = depth_future.result()
                    merge(timings)
                    runtime_caps["depth"] = depth.status != "unavailable"
                except Exception:
                    runtime_caps["depth"] = False
                finally:
                    mark("depth_join_wait_ms", started)
            mark("auxiliary_wall_ms", auxiliary_started)

            if not any(runtime_caps.values()):
                return VisionResult(
                    hazard_level="unknown",
                    hazard_summary="感知模型执行失败",
                    status="unavailable",
                    capabilities=runtime_caps,
                    model_versions=versions,
                    source="cloud",
                    depth=depth,
                    frame_size=frame_size,
                )

            return VisionResult(
                hazard_level="unknown",
                hazard_summary="检测完成，通行状态尚未判定",
                status="ok",
                capabilities=runtime_caps,
                model_versions=versions,
                source="cloud",
                detections=tuple(detections),
                blind_road=blind_road,
                depth=depth,
                frame_size=frame_size,
            )
        finally:
            self._semaphore.release()


class YoloObstacleDetector:
    """可选真实 YOLO 检测适配器：延迟导入 AI 依赖，权重或依赖缺失时优雅降级。"""

    def __init__(
        self,
        model_path: str | Path,
        *,
        version: str = "unknown",
        confidence_threshold: float = 0.45,
        imgsz: int = 320,
        device: str = "cpu",
    ) -> None:
        self._model_path = Path(model_path)
        self._conf = confidence_threshold
        self._imgsz = imgsz
        self._device = device
        self._model = None
        self._cv2 = None
        self._np = None
        self._info = ModelInfo(
            name=self._model_path.name,
            version=version,
            available=False,
            detail="not_loaded",
        )
        self._try_load()

    def _try_load(self) -> None:
        if not self._model_path.is_file():
            self._info = ModelInfo(
                name=self._model_path.name,
                version=self._info.version,
                available=False,
                detail="weights_not_found",
            )
            return
        try:
            import cv2  # type: ignore[import-not-found]
            import numpy as np  # type: ignore[import-not-found]
            from ultralytics import YOLO  # type: ignore[import-not-found]

            self._cv2 = cv2
            self._np = np
            self._model = YOLO(str(self._model_path))
            self._model.to(self._device)
            self._info = ModelInfo(
                name=self._model_path.name,
                version=self._info.version,
                available=True,
                detail="loaded",
            )
        except Exception as exc:
            self._model = None
            self._info = ModelInfo(
                name=self._model_path.name,
                version=self._info.version,
                available=False,
                detail=f"load_failed:{type(exc).__name__}",
            )

    @property
    def model_info(self) -> ModelInfo:
        return self._info

    def detect(self, image_bytes: bytes) -> list[DetectedObject]:
        started = time.perf_counter()
        if not self._info.available or self._model is None or self._cv2 is None or self._np is None:
            raise RuntimeError("YOLO detector is not available")
        buf = self._np.frombuffer(image_bytes, dtype=self._np.uint8)
        frame = self._cv2.imdecode(buf, self._cv2.IMREAD_COLOR)
        if frame is None:
            raise ValueError("Failed to decode image bytes")
        height, width = frame.shape[:2]
        if width <= 0 or height <= 0:
            raise ValueError("Invalid image dimensions")
        mark("yolo_preprocess_ms", started)

        started = time.perf_counter()
        result = self._model.predict(
            source=frame,
            conf=self._conf,
            imgsz=self._imgsz,
            verbose=False,
            device=self._device,
            save=False,
        )[0]
        # 一次取回全部框，代替每个框分别从 GPU 取坐标、置信度和类别。
        rows = result.boxes.data.detach().cpu().numpy()
        mark("yolo_inference_ms", started)

        started = time.perf_counter()
        detections: list[DetectedObject] = []
        names = result.names
        for row in rows:
            x1, y1, x2, y2 = [float(v) for v in row[:4]]
            left = max(0.0, min(1.0, x1 / width))
            top = max(0.0, min(1.0, y1 / height))
            right = max(0.0, min(1.0, x2 / width))
            bottom = max(0.0, min(1.0, y2 / height))
            if left >= right or top >= bottom:
                continue
            cls_idx = int(row[-1])
            label = str(names.get(cls_idx, cls_idx)) if isinstance(names, dict) else str(names[cls_idx])
            conf = max(0.0, min(1.0, float(row[-2])))
            bbox = (round(left, 4), round(top, 4), round(right, 4), round(bottom, 4))
            detections.append(
                DetectedObject(
                    label=label[:64],
                    confidence=round(conf, 4),
                    bbox=bbox,
                    direction=direction_from_bbox(bbox),
                    distance_meters=None,
                )
            )
        mark("yolo_postprocess_ms", started)
        return detections
