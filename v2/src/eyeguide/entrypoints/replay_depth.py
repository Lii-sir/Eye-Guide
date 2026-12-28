"""本地深度回放：同帧相对排序与原图对齐预览，不输出米数或语音。"""

import argparse
import asyncio
from dataclasses import replace
from functools import partial
from importlib.metadata import PackageNotFoundError, version
from io import BytesIO
import json
import os
from pathlib import Path
import sys
import time
from uuid import uuid4

from PIL import Image, ImageDraw

from eyeguide.adapters.depth_anything import DepthConfig
from eyeguide.adapters.fake import SystemClock
from eyeguide.adapters.paddle_blind_road import BlindRoadConfig
from eyeguide.domain.risk_policy import HazardPostProcessor
from eyeguide.domain.risk_fusion import FusionConfig
from eyeguide.domain.session import FrameJob, FrameOutput
from eyeguide.entrypoints.api.vision_config import VisionConfig
from eyeguide.entrypoints.frame_presenter import frame_result_message
from eyeguide.entrypoints.replay_blind_road import save_preview
from eyeguide.entrypoints.replay_obstacles import PROJECT, build_replay_pipeline, file_sha256, local_frames
from eyeguide.runtime.inference_worker import ProcessVisionWorker, WorkerPolicy


def save_depth(artifact, data, detections, directory, seq):
    import numpy as np
    values = np.frombuffer(artifact.values, dtype="<f4").reshape(artifact.height, artifact.width)
    if not np.isfinite(values).all() or values.min() < 0 or values.max() > 1:
        raise ValueError("无效相对深度图")
    prefix = directory / f"depth-{seq:04d}"
    numeric = prefix.with_suffix(".npy")
    gray = prefix.with_suffix(".png")
    preview = directory / f"depth-overlay-{seq:04d}.png"
    np.save(numeric, values, allow_pickle=False)
    with Image.fromarray((values * 65535).round().astype("uint16")) as image:
        image.save(gray)
    # 近为暖色、远为冷色；预览尺寸不加边框或标尺，保持与原图相同。
    color = np.stack((255 * (1 - values), 100 * (1 - abs(values * 2 - 1)), 255 * values), axis=-1).astype("uint8")
    with Image.open(BytesIO(data)) as source, Image.fromarray(color) as heat:
        if source.size != heat.size:
            raise ValueError("深度图与原图尺寸不匹配")
        with source.convert("RGB") as rgb:
            with Image.blend(rgb, heat, .55) as overlay:
                draw = ImageDraw.Draw(overlay)
                for detection in detections[:100]:
                    left, top, right, bottom = detection.bbox
                    draw.rectangle((left * rgb.width, top * rgb.height, right * rgb.width - 1, bottom * rgb.height - 1),
                                   outline=(255, 255, 255), width=2)
                overlay.save(preview)
    return {"relative_map": str(numeric), "relative_png16": str(gray), "overlay": str(preview),
            "width": artifact.width, "height": artifact.height, "finite": True,
            "model_input_width": artifact.input_width, "model_input_height": artifact.input_height,
            "normalization": "per_frame_minmax", "nearer_is_lower": True, "metric_validated": False}


async def replay(args, directory, emit):
    root = args.model_dir.resolve()
    sources = [path.resolve() for path in args.source]
    assets = [root / name for name in ("model.safetensors", "config.json", "preprocessor_config.json")] + sources
    if args.yolo_weights:
        assets.append(args.yolo_weights.resolve())
    blind_args = (args.blind_weights, args.blind_config, args.paddleseg_root)
    if any(blind_args) and not all(blind_args):
        raise ValueError("联合盲道配置不完整")
    if all(blind_args):
        assets += [args.blind_weights, args.blind_config, args.paddleseg_root / "paddleseg/__init__.py"]
    if not all(path.is_file() for path in assets):
        emit({"event": "unavailable", "code": "LOCAL_ASSET_REQUIRED"})
        return 2
    digest = file_sha256(root / "model.safetensors")
    if args.expected_sha256 and digest != args.expected_sha256.lower():
        emit({"event": "unavailable", "code": "MODEL_HASH_MISMATCH"})
        return 2
    depth = DepthConfig(str(root), args.device, args.model_version or f"sha256:{digest[:16]}", include_map=True,
                        max_input_edge=args.depth_max_input_edge)
    blind = BlindRoadConfig(str(args.blind_weights.resolve()), str(args.blind_config.resolve()),
        str(args.paddleseg_root.resolve()), version=f"sha256:{file_sha256(args.blind_weights)[:16]}",
        include_mask=True) if all(blind_args) else None
    config = VisionConfig(backend="yolo" if args.yolo_weights else "depth",
        weights=str(args.yolo_weights.resolve()) if args.yolo_weights else "", device=args.yolo_device,
        version=f"sha256:{file_sha256(args.yolo_weights)[:16]}" if args.yolo_weights else "unversioned",
        blind_road=blind, depth=depth,
        fusion=replace(FusionConfig.from_environment(), enabled=True) if args.fusion else None)
    try:
        transformers_version = version("transformers")
    except PackageNotFoundError:
        transformers_version = "not-installed"
    emit({"event": "replay", "mode": "offline-relative-depth-no-audio", "model_dir": str(root),
          "sha256": digest, "config_sha256": file_sha256(root / "config.json"),
          "preprocessor_sha256": file_sha256(root / "preprocessor_config.json"),
          "config_declares": "metric", "metric_validated": False, "nearer_is_lower": True,
          "normalization": "per_frame_minmax", "transformers": transformers_version, "device": args.device,
          "sources": [{"path": str(path), "sha256": file_sha256(path)} for path in sources]})
    worker = ProcessVisionWorker(partial(build_replay_pipeline, config), WorkerPolicy(
        start_timeout=args.load_timeout, inference_timeout=args.timeout, max_restarts=0))
    clock = SystemClock()
    post = HazardPostProcessor(clock, fusion=config.fusion)
    session, connection = uuid4(), uuid4()
    count = 0
    try:
        started = time.perf_counter()
        await worker.start()
        emit({"event": "model", "state": worker.detail, "load_ms": round((time.perf_counter() - started) * 1000, 2),
              "capabilities": worker.capabilities_snapshot(), "versions": worker.model_versions_snapshot()})
        if not worker.capabilities_snapshot()["depth"]:
            emit({"event": "unavailable", "code": "MODEL_UNAVAILABLE"})
            return 2
        for source in sources:
            frames = local_frames(source, min(args.frames, 30 - count))
            try:
                for data, width, height in frames:
                    count += 1
                    job = FrameJob(str(uuid4()), count, clock.monotonic() * 1000, data, clock.wall_ms(), clock.monotonic() * 1000)
                    started = time.perf_counter()
                    async with worker.turn(str(session), "offline-replay"):
                        raw = await worker.infer(str(session), job)
                    elapsed = (time.perf_counter() - started) * 1000
                    result = replace(post.process(job, raw), speech=None)
                    message = frame_result_message(FrameOutput(job, result, elapsed, clock.wall_ms()), session, connection)
                    depth_preview = save_depth(raw.depth.map, data, raw.detections, directory, count) if raw.depth and raw.depth.map else None
                    mask_preview = save_preview(raw.blind_road.mask, data, directory, count) if raw.blind_road.mask else None
                    emit({"event": "frame", "source": str(source), "width": width, "height": height,
                          "depth_preview": depth_preview, "blind_road_preview": mask_preview,
                          "message": message.model_dump(mode="json")})
                    if raw.status != "ok" or raw.depth is None or raw.depth.status == "unavailable":
                        return 2
            finally:
                frames.close()
            if count >= 30:
                break
        if not count:
            emit({"event": "unavailable", "code": "EMPTY_SOURCE"})
            return 2
        return 0
    finally:
        await worker.close()
        emit({"event": "stopped", "frames": count, "worker_exited": worker.pid is None})


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-dir", type=Path, required=True)
    parser.add_argument("--source", type=Path, nargs="+", required=True)
    parser.add_argument("--device", default="cpu")
    parser.add_argument("--depth-max-input-edge", type=int, default=0,
                        help="0 保留原处理器；例如 518 限制深度输入长边，不改变原图坐标")
    parser.add_argument("--fusion", action="store_true", help="启用三模型证据融合；缺失源保持未知，不生成通行结论")
    parser.add_argument("--model-version", default="")
    parser.add_argument("--expected-sha256", default="")
    parser.add_argument("--frames", type=int, default=1)
    parser.add_argument("--yolo-weights", type=Path)
    parser.add_argument("--yolo-device", default="cpu")
    parser.add_argument("--blind-weights", type=Path)
    parser.add_argument("--blind-config", type=Path)
    parser.add_argument("--paddleseg-root", type=Path)
    parser.add_argument("--load-timeout", type=float, default=120)
    parser.add_argument("--timeout", type=float, default=90)
    parser.add_argument("--output-dir", type=Path)
    args = parser.parse_args(argv)
    if not 1 <= args.frames <= 30 or not 1 <= len(args.source) <= 2:
        parser.error("最多 2 个素材，每个最多 30 帧，总计不超过 30 帧")
    directory = (args.output_dir or PROJECT / ".local" / "depth-replay" / uuid4().hex[:12]).resolve()
    if not directory.is_relative_to((PROJECT / ".local").resolve()):
        parser.error("输出只能写入 V2/.local，不写入 V1")
    try:
        directory.mkdir(parents=True, exist_ok=False)
    except OSError:
        parser.error("输出目录已存在或不可写，请使用新目录")
    for name in ("ultralytics", "matplotlib", "torch", "cuda", "huggingface"):
        (directory / name).mkdir()
    for key, value in {"YOLO_CONFIG_DIR": str(directory / "ultralytics"), "MPLCONFIGDIR": str(directory / "matplotlib"),
                       "TORCH_HOME": str(directory / "torch"), "CUDA_CACHE_PATH": str(directory / "cuda"),
                       "HF_HOME": str(directory / "huggingface"), "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1",
                       "HF_HUB_DISABLE_TELEMETRY": "1", "YOLO_AUTOINSTALL": "false", "YOLO_OFFLINE": "true",
                       "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8"}.items():
        os.environ[key] = value
    sys.dont_write_bytecode = True
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    with (directory / "report.jsonl").open("x", encoding="utf-8") as report:
        def emit(value):
            line = json.dumps(value, ensure_ascii=False, allow_nan=False)
            print(line, flush=True)
            report.write(line + "\n"); report.flush()
        try:
            return asyncio.run(replay(args, directory, emit))
        except (ValueError, OSError, RuntimeError) as error:
            emit({"event": "unavailable", "code": "REPLAY_FAILED", "reason": type(error).__name__})
            return 2


if __name__ == "__main__":
    raise SystemExit(main())
