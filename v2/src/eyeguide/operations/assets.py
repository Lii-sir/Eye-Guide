"""V2自己的资产布局与解释器边界；没有旧环境附加、隐式模型下载或历史目录回退。"""

import importlib.util
import os
from pathlib import Path
import sys

PROJECT = Path(__file__).resolve().parents[3]


def asset_path(name):
    root = Path(os.environ.get("EYEGUIDE_ASSET_DIR", PROJECT/".local/assets")).expanduser()
    root = (root if root.is_absolute() else PROJECT/root).resolve()
    paths = {
        "obstacles": "models/obstacles/yolo26n.pt",
        "blind_weights": "models/blind-road/model.pdparams",
        "blind_config": "models/blind-road/inference.yml",
        "blind_dir": "models/blind-road",
        "paddleseg": "vendor/PaddleSeg",
        "depth": "models/depth-anything-v2",
        "obstacle_sample": "samples/obstacle.jpg",
        "blind_sample": "samples/blind-road.jpg",
    }
    return root/paths[name]


def require_ai_runtime(python=None):
    if python is not None and Path(python).resolve() != Path(sys.executable).resolve():
        raise ValueError("请直接使用目标V2环境执行命令；不支持跨环境附加site-packages")
    prefix = Path(sys.prefix).resolve()
    for name in ("fastapi", "numpy", "torch", "ultralytics", "paddle", "transformers"):
        spec = importlib.util.find_spec(name)
        if spec is None or not spec.origin or not Path(spec.origin).resolve().is_relative_to(prefix):
            raise ValueError("当前环境缺少独立安装的AI依赖："+name+"；请按V2锁文件安装所需extras")
