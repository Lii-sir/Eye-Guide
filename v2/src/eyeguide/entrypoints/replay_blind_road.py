"""本地盲道图片/短视频回放，保存与输入对齐的真实掩码和叠加图，不播放语音。"""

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

from PIL import Image

from eyeguide.adapters.fake import SystemClock
from eyeguide.adapters.paddle_blind_road import BlindRoadConfig
from eyeguide.domain.risk_policy import HazardPostProcessor
from eyeguide.domain.session import FrameJob, FrameOutput
from eyeguide.entrypoints.api.vision_config import VisionConfig
from eyeguide.entrypoints.frame_presenter import frame_result_message
from eyeguide.entrypoints.replay_obstacles import PROJECT, build_replay_pipeline, file_sha256, local_frames
from eyeguide.runtime.inference_worker import ProcessVisionWorker, WorkerPolicy


def save_preview(evidence, data: bytes, directory: Path, seq: int):
    mask_path, overlay_path = directory / f"mask-{seq:04d}.png", directory / f"overlay-{seq:04d}.png"
    with Image.open(BytesIO(evidence.png)) as mask, Image.open(BytesIO(data)) as image:
        if mask.size != image.size or mask.size != (evidence.width, evidence.height):
            raise ValueError("掩码与当前回放帧尺寸不匹配")
        mask.save(mask_path)
        with image.convert("RGB") as frame, Image.new("RGB", image.size, (255, 140, 0)) as color:
            with Image.blend(frame, color, .45) as tinted:
                frame.paste(tinted, mask=mask)
            frame.save(overlay_path)
    return {"mask": str(mask_path), "overlay": str(overlay_path), "width": evidence.width,
            "height": evidence.height, "roi_top": evidence.roi_top, "area_ratio": evidence.area_ratio,
            "foreground_confidence": evidence.foreground_confidence}


async def replay(args, directory, emit):
    weights, config, source_root = args.weights.resolve(), args.config.resolve(), args.paddleseg_root.resolve()
    sources = [source.resolve() for source in args.source]
    assets = [weights, config, source_root / "paddleseg/__init__.py", *sources]
    if args.yolo_weights:
        assets.append(args.yolo_weights.resolve())
    if not all(path.is_file() for path in assets):
        emit({"event": "unavailable", "code": "LOCAL_ASSET_REQUIRED"})
        return 2
    digest = file_sha256(weights)
    if args.expected_sha256 and digest != args.expected_sha256.lower():
        emit({"event": "unavailable", "code": "MODEL_HASH_MISMATCH"})
        return 2
    blind = BlindRoadConfig(str(weights), str(config), str(source_root), device=args.device,
        version=args.model_version or f"sha256:{digest[:16]}", roi_top_ratio=args.roi_top,
        min_confidence=args.min_confidence, min_area_ratio=args.min_area, include_mask=True)
    vision = VisionConfig(backend="yolo" if args.yolo_weights else "blind-road",
        weights=str(args.yolo_weights.resolve()) if args.yolo_weights else "", device=args.yolo_device,
        version=f"sha256:{file_sha256(args.yolo_weights)[:16]}" if args.yolo_weights else "unversioned",
        blind_road=blind)
    try:
        paddle_version = version("paddlepaddle")
    except PackageNotFoundError:
        paddle_version = "not-installed"
    emit({"event": "replay", "mode": "offline-no-audio", "weights": str(weights), "sha256": digest,
          "config": str(config), "config_sha256": file_sha256(config), "paddleseg_root": str(source_root),
          "paddle": paddle_version, "device": args.device, "input_size": 512, "class_id": 1,
          "color": "RGB", "normalization": "val_dataset Normalize in config", "roi_top_ratio": args.roi_top,
          "min_confidence": args.min_confidence, "min_area_ratio": args.min_area,
          "sources": [{"path": str(path), "sha256": file_sha256(path)} for path in sources]})
    worker = ProcessVisionWorker(partial(build_replay_pipeline, vision), WorkerPolicy(
        start_timeout=args.load_timeout, inference_timeout=args.timeout, max_restarts=0))
    clock = SystemClock()
    post = HazardPostProcessor(clock)
    session_id, connection_id = uuid4(), uuid4()
    count = 0
    try:
        started = time.perf_counter()
        await worker.start()
        emit({"event": "model", "state": worker.detail, "load_ms": round((time.perf_counter() - started) * 1000, 2),
              "capabilities": worker.capabilities_snapshot(), "versions": worker.model_versions_snapshot()})
        if not worker.capabilities_snapshot()["blind_road"]:
            emit({"event": "unavailable", "code": "MODEL_UNAVAILABLE"})
            return 2
        for source in sources:
            frames = local_frames(source, min(args.frames, 30 - count))
            try:
                for data, width, height in frames:
                    count += 1
                    job = FrameJob(str(uuid4()), count, clock.monotonic() * 1000, data, clock.wall_ms(), clock.monotonic() * 1000)
                    started = time.perf_counter()
                    async with worker.turn(str(session_id), "offline-replay"):
                        raw = await worker.infer(str(session_id), job)
                    elapsed = (time.perf_counter() - started) * 1000
                    result = replace(post.process(job, raw), speech=None)
                    message = frame_result_message(FrameOutput(job, result, elapsed, clock.wall_ms()), session_id, connection_id)
                    preview = save_preview(raw.blind_road.mask, data, directory, count) if raw.blind_road.mask else None
                    emit({"event": "frame", "source": str(source), "width": width, "height": height,
                          "preview": preview, "message": message.model_dump(mode="json")})
                    if raw.status != "ok":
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
    parser.add_argument("--weights", type=Path, required=True)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--paddleseg-root", type=Path, required=True)
    parser.add_argument("--source", type=Path, nargs="+", required=True)
    parser.add_argument("--device", default="cpu", help="Paddle 设备 cpu 或 gpu:0，不自动回退")
    parser.add_argument("--model-version", default="")
    parser.add_argument("--expected-sha256", default="")
    parser.add_argument("--roi-top", type=float, default=.42)
    parser.add_argument("--min-confidence", type=float, default=.8)
    parser.add_argument("--min-area", type=float, default=.015)
    parser.add_argument("--frames", type=int, default=1, help="每个素材最多帧数，总计最多 30 帧")
    parser.add_argument("--yolo-weights", type=Path, help="可选：同一工作器同时验证障碍物模型")
    parser.add_argument("--yolo-device", default="cpu")
    parser.add_argument("--load-timeout", type=float, default=90)
    parser.add_argument("--timeout", type=float, default=60)
    parser.add_argument("--output-dir", type=Path, help="V2/.local 下的新目录；不覆盖已有预览")
    args = parser.parse_args(argv)
    if not 1 <= args.frames <= 30 or not 1 <= len(args.source) <= 4:
        parser.error("最多 4 个素材，每个最多 30 帧，实际总帧数不超过 30")
    directory = (args.output_dir or PROJECT / ".local" / "blind-road-replay" / uuid4().hex[:12]).resolve()
    if not directory.is_relative_to((PROJECT / ".local").resolve()):
        parser.error("输出只能写入 V2/.local，不写入 V1")
    try:
        directory.mkdir(parents=True, exist_ok=False)
    except OSError:
        parser.error("输出目录已存在或不可写，请使用新目录")
    for name in ("ultralytics", "matplotlib", "torch", "cuda", "paddle", "paddleseg"):
        (directory / name).mkdir()
    for key, value in {"YOLO_CONFIG_DIR": str(directory / "ultralytics"), "MPLCONFIGDIR": str(directory / "matplotlib"),
                       "TORCH_HOME": str(directory / "torch"), "CUDA_CACHE_PATH": str(directory / "cuda"),
                       "PADDLE_HOME": str(directory / "paddle"), "SEG_HOME": str(directory / "paddleseg"),
                       "YOLO_AUTOINSTALL": "false", "YOLO_OFFLINE": "true", "PYTHONDONTWRITEBYTECODE": "1",
                       "PYTHONIOENCODING": "utf-8"}.items():
        os.environ[key] = value
    sys.dont_write_bytecode = True
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    with (directory / "report.jsonl").open("x", encoding="utf-8") as report:
        def emit(value):
            line = json.dumps(value, ensure_ascii=False, allow_nan=False)
            print(line, flush=True)
            report.write(line + "\n")
            report.flush()
        try:
            return asyncio.run(replay(args, directory, emit))
        except (ValueError, OSError, RuntimeError) as error:
            emit({"event": "unavailable", "code": "REPLAY_FAILED", "reason": type(error).__name__})
            return 2


if __name__ == "__main__":
    raise SystemExit(main())
