"""本地图片/短视频经受控 YOLO 工作器回放；不连接手机、不播放语音、不下载权重。"""

import argparse
import asyncio
from contextlib import redirect_stdout
from dataclasses import replace
from functools import partial
import hashlib
from importlib.metadata import PackageNotFoundError, version
from io import BytesIO
import json
import os
from pathlib import Path
import sys
import time
from uuid import uuid4

from PIL import Image, ImageOps

from eyeguide.adapters.frame_validation import validate_jpeg
from eyeguide.adapters.fake import SystemClock
from eyeguide.domain.risk_policy import HazardPostProcessor
from eyeguide.domain.session import FrameJob, FrameOutput
from eyeguide.entrypoints.api.vision_config import VisionConfig, build_worker_pipeline
from eyeguide.entrypoints.frame_presenter import frame_result_message
from eyeguide.runtime.inference_worker import ProcessVisionWorker, WorkerPolicy


PROJECT = Path(__file__).resolve().parents[3]
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}
VIDEO_SUFFIXES = {".mp4", ".avi", ".mov", ".mkv"}


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def build_replay_pipeline(config):
    # 第三方初始化消息走 stderr，stdout 保留为简洁 JSONL；AI 仍只在子进程导入。
    with redirect_stdout(sys.stderr):
        return build_worker_pipeline(config)


def encode_image(image: Image.Image):
    with ImageOps.exif_transpose(image).convert("RGB") as frame:
        frame.thumbnail((1920, 1080))
        output = BytesIO()
        frame.save(output, format="JPEG", quality=85)
        data, width, height = output.getvalue(), frame.width, frame.height
    if len(data) > 1_500_000:
        raise ValueError("编码后的回放帧超过 V2 字节上限")
    validate_jpeg(data, width, height, 1920, 1080, 1920 * 1080)
    return data, width, height


def local_frames(source: Path, limit: int):
    if source.suffix.lower() in IMAGE_SUFFIXES:
        with Image.open(source) as image:
            if image.width * image.height > 40_000_000:
                raise ValueError("图片像素过大，拒绝回放")
            yield encode_image(image)
        return
    if source.suffix.lower() not in VIDEO_SUFFIXES:
        raise ValueError("需要本地图片或 mp4/avi/mov/mkv 短视频")
    import cv2
    capture = cv2.VideoCapture(str(source))
    try:
        if not capture.isOpened():
            raise ValueError("无法打开本地视频")
        if capture.get(cv2.CAP_PROP_FRAME_WIDTH) * capture.get(cv2.CAP_PROP_FRAME_HEIGHT) > 40_000_000:
            raise ValueError("视频尺寸过大，拒绝回放")
        for _ in range(limit):
            ok, frame = capture.read()
            if not ok:
                break
            with Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)) as image:
                yield encode_image(image)
    finally:
        capture.release()


async def replay(args, emit):
    weights, source = args.weights.resolve(), args.source.resolve()
    if not weights.is_file() or not source.is_file():
        emit({"event": "unavailable", "code": "LOCAL_FILE_REQUIRED", "message": "权重和素材必须是已存在的本地文件"})
        return 2
    digest = file_sha256(weights)
    if args.expected_sha256 and digest != args.expected_sha256.lower():
        emit({"event": "unavailable", "code": "MODEL_HASH_MISMATCH"})
        return 2
    config = VisionConfig("yolo", str(weights), args.device, args.model_version or f"sha256:{digest[:16]}",
                          args.confidence, args.image_size)
    runtime_versions = {}
    for name in ("torch", "torchvision", "ultralytics", "numpy", "opencv-python"):
        try:
            runtime_versions[name] = version(name)
        except PackageNotFoundError:
            runtime_versions[name] = "not-installed"
    emit({"event": "replay", "mode": "offline-no-audio", "weights": str(weights), "sha256": digest,
          "model_version": config.version, "device": config.device, "image_size": config.image_size,
          "confidence": config.confidence, "source": str(source), "source_sha256": file_sha256(source),
          "python": sys.version.split()[0], "code_root": str(PROJECT / "src"), "runtime": runtime_versions})
    worker = ProcessVisionWorker(partial(build_replay_pipeline, config), WorkerPolicy(
        start_timeout=args.load_timeout, inference_timeout=args.timeout, max_restarts=0))
    session_id, connection_id = uuid4(), uuid4()
    clock = SystemClock()
    post = HazardPostProcessor(clock)
    frames = local_frames(source, args.frames)
    count = 0
    try:
        started = time.perf_counter()
        await worker.start()
        emit({"event": "model", "state": worker.detail, "load_ms": round((time.perf_counter() - started) * 1000, 2),
              "capabilities": worker.capabilities_snapshot(), "versions": worker.model_versions_snapshot()})
        if not worker.capabilities_snapshot()["obstacles"]:
            emit({"event": "unavailable", "code": "MODEL_UNAVAILABLE", "state": worker.detail})
            return 2
        for seq, (data, width, height) in enumerate(frames, 1):
            job = FrameJob(str(uuid4()), seq, clock.monotonic() * 1000, data, clock.wall_ms(), clock.monotonic() * 1000)
            started = time.perf_counter()
            async with worker.turn(str(session_id), "offline-replay"):
                raw = await worker.infer(str(session_id), job)
            elapsed_ms = (time.perf_counter() - started) * 1000
            # 离线探针展示检测，不模拟实时 TTL、不向任何手机投递或执行语音。
            result = replace(post.process(job, raw), speech=None)
            message = frame_result_message(FrameOutput(job, result, elapsed_ms, clock.wall_ms()), session_id, connection_id)
            emit({"event": "frame", "width": width, "height": height, "message": message.model_dump(mode="json")})
            count += 1
            if raw.status != "ok":
                return 2
        if count == 0:
            emit({"event": "unavailable", "code": "EMPTY_SOURCE"})
            return 2
        return 0
    finally:
        frames.close()
        await worker.close()
        emit({"event": "stopped", "frames": count, "worker_exited": worker.pid is None})


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--weights", type=Path, required=True)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--device", default="cpu", help="cpu 或 cuda:0；不会自动切换设备")
    parser.add_argument("--model-version", default="", help="不填时以权重 SHA-256 标识")
    parser.add_argument("--expected-sha256", default="")
    parser.add_argument("--frames", type=int, default=1, help="图片一帧；视频最多读取指定帧数（1—30）")
    parser.add_argument("--confidence", type=float, default=.45)
    parser.add_argument("--image-size", type=int, default=320)
    parser.add_argument("--load-timeout", type=float, default=60)
    parser.add_argument("--timeout", type=float, default=30, help="离线单帧期限，含首次初始化开销，不是实时延迟承诺")
    parser.add_argument("--report", type=Path, help="可选的新 JSONL 报告，只允许写入 V2/.local，不覆盖已有文件")
    args = parser.parse_args(argv)
    if not 1 <= args.frames <= 30:
        parser.error("frames 必须在 1—30 之间")
    local = PROJECT / ".local" / "vision-replay"
    local.mkdir(parents=True, exist_ok=True)
    for name in ("ultralytics", "matplotlib", "torch", "cuda"):
        (local / name).mkdir(parents=True, exist_ok=True)
    # 防止只读借用旧解释器时，库的自动安装、缓存或配置写入 V1。
    for key, value in {"YOLO_CONFIG_DIR": str(local / "ultralytics"), "MPLCONFIGDIR": str(local / "matplotlib"),
                       "TORCH_HOME": str(local / "torch"), "YOLO_AUTOINSTALL": "false", "YOLO_OFFLINE": "true",
                       "CUDA_CACHE_PATH": str(local / "cuda"),
                       "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8"}.items():
        os.environ[key] = value
    sys.dont_write_bytecode = True
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    report = None
    if args.report:
        report_path = args.report.resolve()
        if not report_path.is_relative_to((PROJECT / ".local").resolve()):
            parser.error("报告只能写入 V2/.local，不写入 V1 或源码目录")
        report_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            report = report_path.open("x", encoding="utf-8")
        except OSError:
            parser.error("报告文件已存在或路径不可写，请选择 V2/.local 下的新文件名")

    def emit(value):
        line = json.dumps(value, ensure_ascii=False, allow_nan=False)
        print(line, flush=True)
        if report is not None:
            report.write(line + "\n")
            report.flush()

    try:
        return asyncio.run(replay(args, emit))
    except (ValueError, OSError, RuntimeError) as error:
        emit({"event": "unavailable", "code": "REPLAY_FAILED", "reason": type(error).__name__})
        return 2
    finally:
        if report is not None:
            report.close()


if __name__ == "__main__":
    raise SystemExit(main())
