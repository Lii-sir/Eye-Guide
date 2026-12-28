"""统一启动/预检；必须显式选择生产或本机联调，不自动迁移/安装依赖。"""

import argparse
import json
import os
from pathlib import Path
import sys

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "src"))
sys.dont_write_bytecode = True
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"


def configure_runtime(root):
    """所有真实服务入口共用的项目缓存边界；不加载模型、不迁移数据库。"""
    os.environ["EYEGUIDE_CACHE_DIR"] = str(root / "cache")
    for key, folder in {"YOLO_CONFIG_DIR": "ultralytics", "MPLCONFIGDIR": "matplotlib", "TORCH_HOME": "torch",
                        "CUDA_CACHE_PATH": "cuda"}.items():
        path = root / "cache" / folder
        path.mkdir(parents=True, exist_ok=True)
        os.environ[key] = str(path)
    os.environ["YOLO_AUTOINSTALL"] = "false"
    os.environ["YOLO_OFFLINE"] = "true"


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", required=True, choices=("production", "local-fake", "local-real"))
    parser.add_argument("--config", type=Path, help="字面 KEY=VALUE 文件；已有进程环境优先")
    parser.add_argument("--check", action="store_true", help="仅预检：不加载模型、不发测试令牌、不迁移")
    parser.add_argument("--offline", action="store_true", help="生产跳过 DB/JWKS 网络时仅列检查，不允许启动")
    args = parser.parse_args()
    try:
        from eyeguide.operations.deployment import load_configuration, preflight
        load_configuration(args.config)
        result = preflight(args.profile, check_connections=not args.offline)
        print(json.dumps(result, ensure_ascii=False, indent=2), flush=True)
        if not result["ready_to_launch"]:
            return 1
        if args.check:
            return 0
        root = Path(result["run_dir"])
        root.mkdir(parents=True, exist_ok=True)
        configure_runtime(root)
        if args.profile == "production":
            os.environ.setdefault("EYEGUIDE_DIAGNOSTICS_FILE", str(root / "runtime-diagnostics.json"))
            os.chdir(root)
            import uvicorn
            uvicorn.run("eyeguide.entrypoints.api.v2_app:create_app", factory=True, host=result["host"], port=result["port"],
                workers=1, access_log=False, ws="websockets-sansio", ws_max_size=4_194_304,
                ssl_certfile=os.environ["EYEGUIDE_TLS_CERT"], ssl_keyfile=os.environ["EYEGUIDE_TLS_KEY"],
                ssl_keyfile_password=os.environ.get("EYEGUIDE_TLS_KEY_PASSWORD"))
            return 0
        import uvicorn
        if args.profile == "local-real":
            from run_real_demo import service_environment
            environment = service_environment(root,
                ai_python=Path(os.environ.get("EYEGUIDE_AI_PYTHON", PROJECT.parent / "v1/.venv/Scripts/python.exe")).resolve(),
                device=os.environ.get("EYEGUIDE_MODEL_DEVICE", "cpu"))
        else:
            from run_fake_demo import demo_environment
            environment = demo_environment(root, process_worker=True)
        # 在同一父进程内复用原装配，Ctrl+C 交给 Uvicorn 优雅收尾，不用包装进程强杀它。
        with environment as (app, ca, cert, key):
            print(f"LOCAL TEST HTTPS: https://localhost:{result['port']}; CA: {ca}; 测试令牌只在运行目录", flush=True)
            uvicorn.run(app, host="127.0.0.1", port=result["port"], workers=1, access_log=False,
                        ws="websockets-sansio", ws_max_size=4_194_304, ssl_certfile=str(cert), ssl_keyfile=str(key))
        return 0
    except KeyboardInterrupt:
        return 130
    except Exception as error:
        print(json.dumps({"ready_to_launch": False, "code": getattr(error, "code", "STARTUP_CHECK_FAILED"),
            "error_type": type(error).__name__,
            "message": str(error) if type(error).__module__ == "eyeguide.operations.backup" else "检查项目依赖或配置，未输出内部异常",
            "action": "检查配置文件、项目锁定依赖和运行目录；不输出连接串/私钥/异常原文"}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
