"""本地 PP-MobileSeg 二类盲道模型；Paddle 只在工作器构造时导入。"""

import copy
from dataclasses import dataclass
from io import BytesIO
import math
import os
from pathlib import Path
import sys
import time

from PIL import Image

from eyeguide.adapters.blind_road_geometry import observe_mask, restore_roi_mask
from eyeguide.adapters.frame_validation import validate_jpeg
from eyeguide.adapters.vision_pipeline import ModelInfo
from eyeguide.runtime.inference_timing import mark


@dataclass(frozen=True)
class BlindRoadConfig:
    weights: str
    config: str
    source_root: str
    device: str = "cpu"
    version: str = "unversioned"
    input_size: int = 512
    class_id: int = 1
    roi_top_ratio: float = .42
    min_confidence: float = .8
    min_area_ratio: float = .015
    include_mask: bool = False

    def __post_init__(self):
        valid_device = self.device == "cpu" or (self.device.startswith("gpu:") and self.device[4:].isdigit())
        if not self.weights or not self.config or not self.source_root or not valid_device:
            raise ValueError("盲道权重、配置、PaddleSeg 源码或设备配置不完整")
        if self.input_size != 512 or self.class_id != 1:
            raise ValueError("本适配器只支持已核实的 512 输入、背景 0/盲道 1 二类模型")
        if (not all(math.isfinite(v) for v in (self.roi_top_ratio, self.min_confidence, self.min_area_ratio))
                or not 0 <= self.roi_top_ratio < .9 or not .5 < self.min_confidence <= 1
                or not 0 < self.min_area_ratio <= 1):
            raise ValueError("盲道 ROI、置信度或面积阈值无效")


def without_pretrained(value):
    """仅修改内存配置；阻止构造骨干时访问训练配置里的远程预训练地址。"""
    if isinstance(value, dict):
        return {key: None if key == "pretrained" else without_pretrained(item) for key, item in value.items()}
    if isinstance(value, list):
        return [without_pretrained(item) for item in value]
    return value


class PaddleBlindRoadSegmenter:
    def __init__(self, config: BlindRoadConfig):
        self.config = config
        self._info = ModelInfo("PP-MobileSeg-Tiny", config.version, False, "not_loaded")
        self._model = None
        self._load()

    @property
    def model_info(self):
        return self._info

    def _load(self):
        cfg = self.config
        weights, config_path, source = Path(cfg.weights), Path(cfg.config), Path(cfg.source_root).resolve()
        if not weights.is_file() or not config_path.is_file() or not (source / "paddleseg/__init__.py").is_file():
            self._info = ModelInfo(self._info.name, cfg.version, False, "local_asset_missing")
            return
        try:
            # 只读加载已登记的第三方源码；运行缓存归V2，不在资产目录生成.pyc。
            sys.dont_write_bytecode = True
            cache = Path(os.environ.get("EYEGUIDE_CACHE_DIR", Path(__file__).resolve().parents[3] / ".local")) / "paddle"
            cache.mkdir(parents=True, exist_ok=True)
            os.environ["PADDLE_HOME"] = str(cache)
            os.environ["SEG_HOME"] = str(cache / "paddleseg")
            import yaml
            import numpy as np
            import cv2
            import paddle

            raw = yaml.safe_load(config_path.read_text(encoding="utf-8"))
            model_cfg = raw["model"]
            if ("_base_" in raw or model_cfg["type"] != "PPMobileSeg" or model_cfg["num_classes"] != 2
                    or model_cfg["backbone"]["type"] != "MobileSeg_Tiny"
                    or raw["val_dataset"]["num_classes"] != 2):
                raise ValueError("unsupported_model_config")
            transforms = raw["val_dataset"]["transforms"]
            if len(transforms) != 1 or transforms[0]["type"] != "Normalize":
                raise ValueError("unsupported_preprocessing")
            mean = np.asarray(transforms[0]["mean"], dtype="float32")
            std = np.asarray(transforms[0]["std"], dtype="float32")
            if (mean.shape != (3,) or std.shape != (3,) or not np.all(np.isfinite(mean))
                    or not np.all(np.isfinite(std)) or not np.all(std > 0)):
                raise ValueError("invalid_normalization")
            sys.path.insert(0, str(source))
            import paddleseg
            if not Path(paddleseg.__file__).resolve().is_relative_to(source):
                raise ValueError("paddleseg_source_conflict")
            from paddleseg.cvlibs import manager
            from paddleseg.cvlibs.builder import Builder

            paddle.set_device(cfg.device)  # 指定设备不可用时明确失败，不静默回退。
            model = Builder(None, [manager.MODELS, manager.BACKBONES]).build_component(
                without_pretrained(copy.deepcopy(model_cfg)))
            state = paddle.load(str(weights))
            expected = model.state_dict()
            if set(expected) != set(state) or any(tuple(expected[k].shape) != tuple(state[k].shape) for k in expected):
                raise ValueError("checkpoint_mismatch")
            model.set_state_dict(state)
            model.eval()
            self._paddle, self._np, self._cv2 = paddle, np, cv2
            self._mean, self._std, self._model = mean, std, model
            self._info = ModelInfo(self._info.name, cfg.version, True, "loaded")
        except Exception as error:
            self._model = None
            self._info = ModelInfo(self._info.name, cfg.version, False, "load_failed:" + type(error).__name__)

    def segment(self, image_bytes):
        return self._segment(image_bytes, ())

    def segment_with_detections(self, image_bytes, detections):
        return self._segment(image_bytes, detections)

    def _segment(self, image_bytes, detections):
        started = time.perf_counter()
        if self._model is None:
            raise RuntimeError("盲道模型不可用")
        with Image.open(BytesIO(image_bytes)) as source:
            width, height = source.size
            validate_jpeg(image_bytes, width, height, 1920, 1080, 1920 * 1080)
            rgb = self._np.asarray(source.convert("RGB"), dtype="uint8")
        top = int(round(height * self.config.roi_top_ratio))
        resized = self._cv2.resize(rgb[top:, :], (512, 512), interpolation=self._cv2.INTER_LINEAR)
        normalized = (resized.astype("float32") / 255.0 - self._mean) / self._std
        tensor = self._paddle.to_tensor(normalized.transpose(2, 0, 1)[None], dtype="float32")
        mark("blind_preprocess_ms", started)
        started = time.perf_counter()
        with self._paddle.no_grad():
            logits = self._model(tensor)[0]
            if tuple(logits.shape) != (1, 2, 512, 512):
                raise ValueError("分割输出尺寸不匹配")
            probability = self._paddle.nn.functional.softmax(logits, axis=1)[0, 1].cpu().numpy()
        mark("blind_inference_ms", started)
        started = time.perf_counter()
        if not self._np.all(self._np.isfinite(probability)):
            raise ValueError("分割输出包含非有限值")
        accepted = probability >= self.config.min_confidence
        confidence = float(probability[accepted].mean()) if accepted.any() else 0.0
        background = float((1 - probability).mean())
        with Image.fromarray(accepted.astype("uint8") * 255) as reduced:
            mask = restore_roi_mask(reduced, width, height, top)
        try:
            return observe_mask(mask, roi_top=top, foreground_confidence=confidence,
                background_confidence=background, raw_foreground=bool((probability >= .5).any()),
                min_confidence=self.config.min_confidence, min_area_ratio=self.config.min_area_ratio,
                include_mask=self.config.include_mask, detections=detections)
        finally:
            mask.close()
            mark("blind_postprocess_ms", started)
