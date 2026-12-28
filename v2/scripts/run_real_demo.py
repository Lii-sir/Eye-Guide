"""本机真实三模型 HTTPS 服务；只读复用同 ABI AI 包，后端依赖来自 V2。"""

from contextlib import contextmanager
from dataclasses import replace
import argparse
import json
import logging
import os
from pathlib import Path
import subprocess
import sys

PROJECT = Path(__file__).resolve().parents[1]
REPOSITORY = PROJECT.parent
sys.path.insert(0, str(PROJECT / "src"))
sys.dont_write_bytecode = True
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"


def attach_ai_environment(ai_python: Path):
    info = json.loads(subprocess.check_output([str(ai_python), "-B", "-c",
        "import json,sys,sysconfig; print(json.dumps(dict(version=list(sys.version_info[:2]),site=sysconfig.get_paths()['purelib'])))"], text=True))
    if tuple(info["version"]) != sys.version_info[:2]:
        raise ValueError("服务和 AI 解释器 ABI 不同，请先运行 prepare_service_runtime.ps1，再使用 V2/.venv-service")
    site = Path(info["site"]).resolve()
    if not site.is_dir():
        raise ValueError("AI 包目录不存在")
    # 后端环境优先；只附加 AI 包目录，不执行旧环境 .pth，不加载 V1 同名应用包。
    if str(site) not in sys.path:
        sys.path.append(str(site))


@contextmanager
def service_environment(directory: Path, *, ai_python: Path, device="cpu", ttl_ms=500,
                        yolo_weights=None, blind_weights=None, blind_config=None, paddleseg_root=None, depth_dir=None,
                        depth_max_input_edge=None, test_identity_minutes=20, parallel_auxiliary=None):
    attach_ai_environment(ai_python)
    log = logging.getLogger("eyeguide.runtime.inference_worker")
    if not log.handlers:
        log.addHandler(logging.StreamHandler(sys.stderr))
    log.setLevel(logging.INFO)
    import uvicorn  # 验证在附加路径后仍优先使用新后端环境。
    from run_fake_demo import demo_environment
    from eyeguide.adapters.depth_anything import DepthConfig
    from eyeguide.adapters.paddle_blind_road import BlindRoadConfig
    from eyeguide.domain.risk_fusion import FusionConfig
    from eyeguide.entrypoints.api.v2_sessions import DEFAULT_LIMITS
    from eyeguide.entrypoints.api.vision_config import VisionConfig, warmup_shapes_from_environment, parallel_auxiliary_from_environment
    from eyeguide.entrypoints.replay_obstacles import file_sha256

    yolo_weights = Path(yolo_weights or REPOSITORY / "v1/weights/yolo26n.pt").resolve()
    blind_weights = Path(blind_weights or REPOSITORY / "v1/models/blind_road_pp_mobileseg_tiny/model.pdparams").resolve()
    blind_config = Path(blind_config or blind_weights.parent / "pp_mobileseg_tiny_blind_road_512x512.yml").resolve()
    paddleseg_root = Path(paddleseg_root or REPOSITORY / "v1/.tmp/PaddleSeg").resolve()
    depth_dir = Path(depth_dir or REPOSITORY / "v1/models/depth-anything-v2").resolve()
    version = lambda path: "sha256:" + file_sha256(path)[:16] if path.is_file() else "missing"
    config = VisionConfig("yolo", str(yolo_weights), device, version(yolo_weights),
        blind_road=BlindRoadConfig(str(blind_weights), str(blind_config), str(paddleseg_root),
                                   version=version(blind_weights)),
        depth=DepthConfig(str(depth_dir), device, version(depth_dir / "model.safetensors"),
            max_input_edge=int(os.environ.get("EYEGUIDE_DEPTH_MAX_INPUT_EDGE", "0"))
                           if depth_max_input_edge is None else depth_max_input_edge),
        fusion=replace(FusionConfig.from_environment(), enabled=True), warmup=True,
        warmup_shapes=warmup_shapes_from_environment())
    config = replace(config, parallel_auxiliary=parallel_auxiliary_from_environment(config.blind_road, config.depth)
                     if parallel_auxiliary is None else parallel_auxiliary)
    local = Path(os.environ.get("EYEGUIDE_CACHE_DIR", PROJECT / ".local" / "real-demo-cache"))
    for name in ("ultralytics", "matplotlib", "torch", "cuda"):
        (local / name).mkdir(parents=True, exist_ok=True)
    for key, value in {"YOLO_CONFIG_DIR": str(local / "ultralytics"), "MPLCONFIGDIR": str(local / "matplotlib"),
                       "TORCH_HOME": str(local / "torch"), "CUDA_CACHE_PATH": str(local / "cuda"),
                       "YOLO_AUTOINSTALL": "false", "YOLO_OFFLINE": "true", "PYTHONIOENCODING": "utf-8"}.items():
        os.environ[key] = value
    os.environ.setdefault("EYEGUIDE_MODEL_START_TIMEOUT_SECONDS", "120")
    os.environ.setdefault("EYEGUIDE_INFERENCE_TIMEOUT_SECONDS", "30")
    limits = DEFAULT_LIMITS.model_copy(update={"result_ttl_ms": ttl_ms})
    with demo_environment(directory, vision_config=config, session_limits=limits,
                          test_identity_minutes=test_identity_minutes) as environment:
        yield environment


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ai-python", type=Path, default=REPOSITORY / "v1/.venv/Scripts/python.exe")
    parser.add_argument("--device", default="cpu")
    parser.add_argument("--parallel-auxiliary", action=argparse.BooleanOptionalAction, default=None,
                        help="CPU盲道与CUDA深度同帧重叠；默认auto，--no-parallel-auxiliary用于串行对照")
    parser.add_argument("--depth-max-input-edge", type=int, help="可选深度长边限制；0 保持原模型配置，518 用于低延迟对照")
    parser.add_argument("--port", type=int, default=8443)
    parser.add_argument("--state-dir", type=Path, default=PROJECT / ".local/real-demo")
    parser.add_argument("--result-ttl-ms", type=float, default=500, help="默认保持实时 500ms；固定样本功能验收须显式选较长期限")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535 or not 0 < args.result_ttl_ms <= 30000:
        parser.error("端口或 TTL 无效")
    with service_environment(args.state_dir.resolve(), ai_python=args.ai_python, device=args.device,
                             ttl_ms=args.result_ttl_ms, depth_max_input_edge=args.depth_max_input_edge,
                             parallel_auxiliary=args.parallel_auxiliary) as (app, ca, cert, key):
        import uvicorn
        from eyeguide.runtime.connection_lease import ConnectionPolicy
        print(f"Real HTTPS: https://localhost:{args.port}; CA: {ca}", flush=True)
        print("模型加载和预热尚需等待；/readyz 返回 200 后才可开始采集。", flush=True)
        print(f"测试令牌位于 {args.state_dir}；本机临时签名身份，不是生产 IdP 登录。TTL={args.result_ttl_ms}ms", flush=True)
        uvicorn.run(app, host="127.0.0.1", port=args.port, workers=1, access_log=False,
                    ws="websockets-sansio", ws_max_size=ConnectionPolicy().max_message_bytes,
                    ssl_certfile=str(cert), ssl_keyfile=str(key))


if __name__ == "__main__":
    main()
