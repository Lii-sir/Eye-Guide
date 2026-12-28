"""本地 Depth Anything V2 接入；未验证的 metric 头仅用于相对排序。"""

from dataclasses import dataclass
from io import BytesIO
import json
import math
import os
import time
from pathlib import Path

from PIL import Image

from eyeguide.adapters.depth_geometry import depth_range_status, depth_size_override, foot_region
from eyeguide.adapters.frame_validation import validate_jpeg
from eyeguide.adapters.vision_pipeline import ModelInfo
from eyeguide.domain.session import DepthAssessment, RelativeDepthMap, RelativeDepthRegion
from eyeguide.runtime.inference_timing import mark, note


@dataclass(frozen=True)
class DepthConfig:
    model_dir: str
    device: str = "cpu"
    version: str = "unversioned"
    include_map: bool = False
    max_input_edge: int = 0

    def __post_init__(self):
        valid = self.device in ("cpu", "mps") or (self.device.startswith("cuda:") and self.device[5:].isdigit())
        if not self.model_dir or not valid:
            raise ValueError("深度模型目录或设备配置无效")
        if (type(self.max_input_edge) is not int or self.max_input_edge != 0 and
                (not 280 <= self.max_input_edge <= 1036 or self.max_input_edge % 14)):
            raise ValueError("深度输入长边上限需为 0（保留原配置）或 280—1036 间 14 的倍数")


class LocalDepthAnythingEstimator:
    def __init__(self, config: DepthConfig):
        self.config = config
        self._model = None
        self._info = ModelInfo("DepthAnythingV2", config.version, False, "not_loaded")
        self._load()

    @property
    def model_info(self):
        return self._info

    @property
    def supports_background_inference(self):
        # 本适配器在每次调用内进入inference_mode、显式选择设备并同步回CPU。
        return self.config.device.startswith("cuda:")

    def _load(self):
        root = Path(self.config.model_dir)
        if not all((root / name).is_file() for name in ("config.json", "preprocessor_config.json", "model.safetensors")):
            self._info = ModelInfo(self._info.name, self.config.version, False, "local_asset_missing")
            return
        try:
            raw = json.loads((root / "config.json").read_text(encoding="utf-8"))
            pre = json.loads((root / "preprocessor_config.json").read_text(encoding="utf-8"))
            # 只支持本轮已核实的头和数值方向，不猜测其他权重的相对/逆深度语义。
            if (raw.get("model_type") != "depth_anything" or raw.get("depth_estimation_type") != "metric"
                    or raw.get("max_depth") != 20 or raw.get("backbone") is not None
                    or raw.get("use_pretrained_backbone", False) or raw.get("auto_map")
                    or raw["backbone_config"]["patch_size"] != 14):
                raise ValueError("unsupported_depth_semantics")
            if (pre.get("image_processor_type") != "DPTImageProcessor" or pre.get("resample") != 3
                    or pre.get("size") != {"height": 518, "width": 518} or pre.get("ensure_multiple_of") != 14
                    or not pre.get("keep_aspect_ratio") or pre.get("do_pad")
                    or not all(pre.get(key) for key in ("do_resize", "do_rescale", "do_normalize"))
                    or not math.isclose(pre.get("rescale_factor", 0), 1 / 255)):
                raise ValueError("unsupported_depth_preprocessing")
            if pre.get("image_mean") != [.485, .456, .406] or pre.get("image_std") != [.229, .224, .225]:
                raise ValueError("unsupported_depth_normalization")
            cache = Path(os.environ.get("EYEGUIDE_CACHE_DIR", Path(__file__).resolve().parents[3] / ".local")) / "depth-anything"
            cache.mkdir(parents=True, exist_ok=True)
            os.environ["HF_HOME"] = str(cache)
            os.environ["HF_HUB_OFFLINE"] = "1"
            os.environ["TRANSFORMERS_OFFLINE"] = "1"
            os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
            import numpy as np
            import torch
            from transformers import AutoImageProcessor, AutoModelForDepthEstimation

            processor = AutoImageProcessor.from_pretrained(str(root), local_files_only=True, trust_remote_code=False)
            model, info = AutoModelForDepthEstimation.from_pretrained(
                str(root), local_files_only=True, trust_remote_code=False, use_safetensors=True, output_loading_info=True)
            if any(info.get(key) for key in ("missing_keys", "unexpected_keys", "mismatched_keys", "error_msgs")):
                raise ValueError("depth_checkpoint_mismatch")
            self._model = model.to(self.config.device).eval()
            self._processor, self._torch, self._np = processor, torch, np
            self._info = ModelInfo(self._info.name, self.config.version, True, "loaded_relative_only")
        except Exception as error:
            self._model = None
            self._info = ModelInfo(self._info.name, self.config.version, False, "load_failed:" + type(error).__name__)

    def estimate(self, image_bytes, detections) -> DepthAssessment:
        started = time.perf_counter()
        if self._model is None:
            raise RuntimeError("深度模型不可用")
        with Image.open(BytesIO(image_bytes)) as image:
            width, height = image.size
            validate_jpeg(image_bytes, width, height, 1920, 1080, 1920 * 1080)
            with image.convert("RGB") as rgb:
                size = depth_size_override(width, height, self.config.max_input_edge)
                # 仅改变深度模型的整图采样密度，YOLO/盲道仍读取同一份原始 JPEG。
                options = {"size": size, "keep_aspect_ratio": False} if size else {}
                inputs = self._processor(images=rgb, return_tensors="pt", **options)
        inputs = {key: value.to(self.config.device) for key, value in inputs.items()}
        pixels = inputs["pixel_values"]
        if pixels.ndim != 4 or tuple(pixels.shape[:2]) != (1, 3) or any(size % 14 for size in pixels.shape[-2:]):
            raise ValueError("深度预处理尺寸不匹配")
        if self.config.max_input_edge and max(pixels.shape[-2:]) > self.config.max_input_edge:
            raise ValueError("深度输入超过配置长边上限")
        note("depth_input_width", int(pixels.shape[-1]))
        note("depth_input_height", int(pixels.shape[-2]))
        note("depth_output_width", width)
        note("depth_output_height", height)
        if self.config.device.startswith("cuda:"):
            self._torch.cuda.synchronize(self.config.device)
        mark("depth_preprocess_ms", started)
        started = time.perf_counter()
        with self._torch.inference_mode():
            predicted = self._model(**inputs).predicted_depth
            if predicted.ndim != 3 or predicted.shape[0] != 1:
                raise ValueError("深度输出维度不匹配")
            restored = self._torch.nn.functional.interpolate(predicted.unsqueeze(1), size=(height, width),
                mode="bicubic", align_corners=False)[0, 0].float().cpu().numpy()
        mark("depth_inference_ms", started)
        started = time.perf_counter()
        if restored.shape != (height, width):
            raise ValueError("深度图未对齐原图")
        finite = bool(self._np.isfinite(restored).all())
        low, high = (float(restored.min()), float(restored.max())) if finite else (0.0, 0.0)
        status = depth_range_status(low, high, finite)
        if status != "ok":
            mark("depth_postprocess_ms", started)
            return DepthAssessment(status, width, height)
        relative = self._np.clip((restored - low) / (high - low), 0, 1).astype("<f4")
        regions = []
        for index, detection in enumerate(detections[:100]):
            roi = foot_region(detection.bbox, width, height)
            value = None
            if roi is not None:
                x1, y1, x2, y2 = roi
                value = float(self._np.percentile(relative[y1:y2, x1:x2], 35))
            regions.append(RelativeDepthRegion(index, value))
        artifact = RelativeDepthMap(relative.tobytes(), width, height,
            int(pixels.shape[-1]), int(pixels.shape[-2])) if self.config.include_map else None
        mark("depth_postprocess_ms", started)
        return DepthAssessment("ok", width, height, tuple(regions), artifact)

    def estimate_distances(self, image_bytes, detections):
        """兼容原端口名称；相对信息由 estimate 返回，绝不填充 distance_meters。"""
        self.estimate(image_bytes, detections)
        return list(detections)
