"""少量真实样本的串行/同帧并行等价检查；不播放语音，不作性能或现场安全承诺。"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
from uuid import uuid4

from run_real_demo import PROJECT, REPOSITORY, attach_ai_environment


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ai-python", type=Path, default=REPOSITORY / "v1/.venv/Scripts/python.exe")
    parser.add_argument("--device", default="cuda:0")
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--yolo-weights", type=Path, default=REPOSITORY / "v1/weights/yolo26n.pt")
    parser.add_argument("--blind-dir", type=Path, default=REPOSITORY / "v1/models/blind_road_pp_mobileseg_tiny")
    parser.add_argument("--paddleseg-root", type=Path, default=REPOSITORY / "v1/.tmp/PaddleSeg")
    parser.add_argument("--depth-dir", type=Path, default=REPOSITORY / "v1/models/depth-anything-v2")
    parser.add_argument("--source", type=Path, nargs="+", default=[
        REPOSITORY / "v1/.venv/Lib/site-packages/ultralytics/assets/bus.jpg",
        REPOSITORY / "v1/datasets/blind_road_paddleseg/images/val/-_-_71_005_jpeg_jpg.rf.246c07c2774a6810477993017494476e.jpg"])
    args = parser.parse_args()
    if not args.device.startswith("cuda:") or not 1 <= len(args.source) <= 2:
        parser.error("本检查仅CPU盲道+CUDA深度，最多2张本地图片")
    directory = (args.output_dir or PROJECT / ".local/parallel-equivalence" / uuid4().hex[:8]).resolve()
    if not directory.is_relative_to((PROJECT / ".local").resolve()) or directory.exists():
        parser.error("输出必须为v2/.local下的新目录")
    directory.mkdir(parents=True)
    os.environ["EYEGUIDE_CACHE_DIR"] = str(directory / "cache")
    for name, folder in (("YOLO_CONFIG_DIR", "ultralytics"), ("MPLCONFIGDIR", "matplotlib"), ("TORCH_HOME", "torch"), ("CUDA_CACHE_PATH", "cuda")):
        path = directory / "cache" / folder; path.mkdir(parents=True, exist_ok=True); os.environ[name] = str(path)
    os.environ["YOLO_AUTOINSTALL"] = "false"
    os.environ["YOLO_OFFLINE"] = "true"
    attach_ai_environment(args.ai_python)
    import numpy as np
    from eyeguide.adapters.depth_anything import DepthConfig
    from eyeguide.adapters.paddle_blind_road import BlindRoadConfig
    from eyeguide.adapters.vision_pipeline import CompositeVisionPipeline
    from eyeguide.domain.risk_fusion import FusionConfig
    from eyeguide.entrypoints.api.vision_config import VisionConfig, build_worker_pipeline
    from eyeguide.entrypoints.replay_obstacles import local_frames
    config = VisionConfig("yolo", str(args.yolo_weights.resolve()), args.device,
        blind_road=BlindRoadConfig(str((args.blind_dir/"model.pdparams").resolve()),
            str((args.blind_dir/"pp_mobileseg_tiny_blind_road_512x512.yml").resolve()), str(args.paddleseg_root.resolve()), include_mask=True),
        depth=DepthConfig(str(args.depth_dir.resolve()), args.device, include_map=True, max_input_edge=518),
        fusion=FusionConfig(enabled=True), warmup=True)
    serial = build_worker_pipeline(config)
    parallel = CompositeVisionPipeline(obstacle_detector=serial._obstacle, depth_estimator=serial._depth,
        blind_road_segmenter=serial._blind_road, max_concurrency=1, collect_evidence=True,
        warmup_shapes=config.warmup_shapes, parallel_auxiliary=True)
    results = []
    try:
        serial.warmup(); parallel.warmup()
        for index, source in enumerate(args.source):
            frames = local_frames(source.resolve(), 1)
            try: data, width, height = next(frames)
            finally: frames.close()
            before, after = serial.analyze(data), parallel.analyze(data)
            assert before.status == after.status == "ok"
            assert before.capabilities == after.capabilities and all(before.capabilities.values())
            assert before.detections == after.detections and before.blind_road == after.blind_road
            assert before.frame_size == after.frame_size == (width, height)
            a, b = before.depth, after.depth
            assert a.status == b.status == "ok" and a.width == b.width == width and a.height == b.height == height
            assert a.map is not None and b.map is not None
            av = np.frombuffer(a.map.values, dtype="<f4"); bv = np.frombuffer(b.map.values, dtype="<f4")
            assert np.isfinite(bv).all() and np.allclose(av, bv, rtol=0, atol=1e-6)
            assert len(a.regions) == len(b.regions)
            for left, right in zip(a.regions, b.regions):
                assert left.detection_index == right.detection_index
                assert left.relative_depth is None and right.relative_depth is None or abs(left.relative_depth-right.relative_depth) <= 1e-6
            results.append({"sample_index": index, "width": width, "height": height, "observations_equal": True,
                "relative_depth_max_absolute_difference": float(np.max(np.abs(av-bv))),
                "blind_mask_sha256": hashlib.sha256(after.blind_road.mask.png).hexdigest() if after.blind_road.mask else None,
                "serial_timings": before.timings, "parallel_timings": after.timings})
    finally:
        parallel.close(); serial.close()
    output = {"device": args.device, "mode": "same_models_two_images_only", "results": results,
              "scope": "same-frame numerical check, not alert accuracy or field safety"}
    (directory / "report.json").write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(output, ensure_ascii=False))


if __name__ == "__main__":
    main()
