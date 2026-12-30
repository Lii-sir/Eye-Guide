"""显式区分生产与本机联调；预检不迁移、不加载模型、不生成凭据。"""

from datetime import datetime, timezone
import importlib.util
from dataclasses import replace
import ipaddress
import json
import os
from pathlib import Path
import socket
import ssl
import sys
from urllib.request import HTTPRedirectHandler, HTTPSHandler, ProxyHandler, build_opener

from eyeguide.operations.backup import OperationError, PROJECT, output_path, sha256


def require(value):
    if not value:
        raise ValueError("required check failed")
    return value


def validate_database_tls(url):
    from eyeguide.operations.backup import pg_parameters
    values = pg_parameters(url)
    require(values.get("sslmode") == "verify-full")
    require(values.get("sslrootcert") and Path(values["sslrootcert"]).is_file())
    return values


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def load_configuration(path):
    """只解析字面 KEY=VALUE；进程环境优先，不执行脚本或变量插值。"""
    if not path:
        return
    values = {}
    for line in Path(path).read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, separator, value = line.partition("=")
        key, value = key.strip(), value.strip()
        if not separator or not key.startswith("EYEGUIDE_") or not key.replace("_", "").isalnum() or key in values:
            raise OperationError("CONFIG_FORMAT_INVALID", "配置需要唯一 EYEGUIDE_* 字面 KEY=VALUE 行")
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        values[key] = value
    for key, value in values.items():
        os.environ.setdefault(key, value)


def runtime_location(profile):
    value = os.environ.get("EYEGUIDE_RUN_DIR")
    if profile == "production" and not value:
        raise OperationError("RUN_DIR_REQUIRED", "生产环境需要独立已创建的 EYEGUIDE_RUN_DIR")
    root = output_path(value or PROJECT / ".local" / ("delivery-" + profile))
    if root.is_relative_to(PROJECT / "src") or root.is_relative_to(PROJECT / "scripts"):
        raise OperationError("RUN_DIR_INVALID", "运行数据目录不能位于代码目录")
    return root


def bind_check(host, port):
    address = ipaddress.ip_address("127.0.0.1" if host == "localhost" else host)
    family = socket.AF_INET6 if address.version == 6 else socket.AF_INET
    with socket.socket(family, socket.SOCK_STREAM) as listener:
        listener.bind((str(address), port))


def tls_check(cert, key):
    from cryptography import x509
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key, password=os.environ.get("EYEGUIDE_TLS_KEY_PASSWORD", ""))
    certificate = x509.load_pem_x509_certificate(Path(cert).read_bytes())
    now = datetime.now(timezone.utc)
    if not certificate.not_valid_before_utc <= now < certificate.not_valid_after_utc:
        raise ValueError("certificate expired or not yet valid")


def preflight(profile, *, check_connections=True):
    if profile not in ("production", "local-fake", "local-real"):
        raise OperationError("PROFILE_REQUIRED", "需要明确选择 production/local-fake/local-real")
    checks = []
    def check(name, action, failure):
        try:
            value = action()
            checks.append({"name": name, "ok": True})
            return value
        except Exception:
            checks.append({"name": name, "ok": False, "action": failure})
            return None

    root = runtime_location(profile)
    host = os.environ.get("EYEGUIDE_HOST", "127.0.0.1")
    try:
        port = int(os.environ.get("EYEGUIDE_PORT", "8443"))
        if not 1 <= port <= 65535:
            raise ValueError()
    except ValueError:
        raise OperationError("PORT_INVALID", "EYEGUIDE_PORT 需在 1—65535 之间") from None
    if profile != "production" and host not in ("127.0.0.1", "localhost"):
        raise OperationError("LOCAL_LOOPBACK_REQUIRED", "本机测试身份服务只能监听回环地址")
    check("port", lambda: bind_check(host, port), "检查监听 IP、端口占用和权限；启动时还会重新绑定")
    check("python", lambda: require(sys.version_info[:2] in ((3, 10), (3, 11))),
          "需要 Python3.10 或3.11；不要改系统 Python")
    for module in ("uvicorn", "fastapi", "pydantic", "sqlalchemy", "alembic", "PIL", "jwt", "cryptography", "websockets"):
        check("dependency:" + module, lambda module=module: require(importlib.util.find_spec(module)),
              "按 uv.lock 安装当前项目环境依赖")
    from eyeguide.application.runtime_instance import InstanceLeasePolicy
    from eyeguide.runtime.inference_worker import WorkerPolicy
    check("instance_lease_policy", InstanceLeasePolicy.from_environment, "实例租期/续租周期配置必须有效")
    check("worker_policy", lambda: WorkerPolicy.from_environment(max_sessions=2, max_frame_bytes=1_500_000),
          "工作器启动/推理/重启期限配置必须有效")
    vision = None
    if profile == "production":
        navigation_provider = os.environ.get("EYEGUIDE_NAVIGATION_PROVIDER", "disabled")
        check("navigation_provider", lambda: require(navigation_provider in ("disabled", "amap")),
              "生产地图只能 disabled/amap；演示不可用于生产")
        if navigation_provider == "amap":
            check("amap_web_key", lambda: require(os.environ.get("EYEGUIDE_AMAP_WEB_API_KEY", "").strip() not in ("", "CHANGE_ME")),
                  "配置实际高德Web服务Key；不放入Android应用或日志")
        check("dependency:psycopg", lambda: require(importlib.util.find_spec("psycopg")), "安装锁定的 PostgreSQL 后端驱动")
        if not check_connections:
            checks.append({"name": "production_network", "ok": False,
                           "action": "--offline 未检查数据库/JWKS，仅供列配置，不能据此启动生产"})
        check("run_directory", lambda: require(root.is_dir() and os.access(root, os.W_OK)),
              "创建服务账号可写的独立运行目录；保留现有目录 ACL")
        for name in ("EYEGUIDE_TLS_CERT", "EYEGUIDE_TLS_KEY", "EYEGUIDE_DATABASE_URL", "EYEGUIDE_OIDC_ISSUER",
                     "EYEGUIDE_OIDC_AUDIENCE", "EYEGUIDE_OIDC_JWKS_URL", "EYEGUIDE_VISION_BACKEND"):
            check(name, lambda name=name: require(os.environ.get(name)), "配置必填变量 " + name)
        from eyeguide.entrypoints.api.service_config import ServiceConfig
        from eyeguide.entrypoints.api.vision_config import VisionConfig
        service = check("production_identity", ServiceConfig.from_environment, "配置真实 PostgreSQL、HTTPS issuer/JWKS 和 audience")
        if service:
            check("production_placeholders", lambda: require(all(".invalid" not in value and "CHANGE_ME" not in value
                for value in (service.issuer, service.jwks_url, service.database_url))),
                "替换生产示例占位符，不能使用本机测试身份")
            check("production_database_tls", lambda: validate_database_tls(service.database_url),
                  "生产PG连接须显式verify-full和受信CA，不降级数据库TLS")
        for name in ("EYEGUIDE_TLS_CERT", "EYEGUIDE_TLS_KEY", "EYEGUIDE_YOLO_WEIGHTS", "EYEGUIDE_BLIND_ROAD_WEIGHTS",
                     "EYEGUIDE_BLIND_ROAD_CONFIG", "EYEGUIDE_PADDLESEG_ROOT", "EYEGUIDE_DEPTH_MODEL_DIR", "EYEGUIDE_DIAGNOSTICS_FILE"):
            if os.environ.get(name):
                path = Path(os.environ[name])
                os.environ[name] = str(path.resolve() if path.is_absolute() else (root / path).resolve())
        check("tls_certificate_key", lambda: tls_check(os.environ.get("EYEGUIDE_TLS_CERT", ""), os.environ.get("EYEGUIDE_TLS_KEY", "")),
              "提供有效且匹配的 TLS 证书/私钥（不复制到仓库）；检查证书有效期")
        vision = check("vision_configuration", VisionConfig.from_environment, "检查真实模型配置、设备、尺寸和阈值")
        if vision:
            check("production_real_backend", lambda: require(vision.backend not in ("fake", "process-fake")),
                  "生产必须显式选择真实后端，不默认回退 Fake")
        if service and check_connections and all(item["ok"] for item in checks):
            def database_check():
                from sqlalchemy import create_engine, text
                from eyeguide.adapters.identity_store import SCHEMA_REVISION
                engine = create_engine(service.database_url, connect_args={"connect_timeout": 5}, hide_parameters=True)
                try:
                    with engine.connect() as connection:
                        if connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() != SCHEMA_REVISION:
                            raise ValueError("migration mismatch")
                finally:
                    engine.dispose()
            check("database_revision", database_check, "检查数据库可达、权限及迁移版本；启动不自动迁移")
            def jwks_check():
                with build_opener(ProxyHandler({}), HTTPSHandler(context=ssl.create_default_context(cafile=service.oidc_ca_file)), NoRedirect()).open(service.jwks_url, timeout=5) as response:
                    value = response.read(262145)
                if len(value) > 262144 or not json.loads(value).get("keys"):
                    raise ValueError("JWKS missing")
            check("oidc_jwks", jwks_check, "检查可信 HTTPS JWKS 网络和公钥发布；仍须实际登录验收")
    if profile != "production":
        certs = [root / name for name in ("ca.crt", "server.crt", "server.key")]
        if any(path.exists() for path in certs):
            check("existing_demo_tls", lambda: tls_check(certs[1], certs[2]) if all(path.is_file() for path in certs)
                  else require(False), "本机证书缺失/过期，请选新运行目录并重新信任其测试 CA")
        if (root / "demo.sqlite3").exists():
            from eyeguide.operations.backup import sqlite_summary
            from eyeguide.adapters.identity_store import SCHEMA_REVISION
            check("existing_demo_database", lambda: require(sqlite_summary(root / "demo.sqlite3")["revision"] == SCHEMA_REVISION),
                  "已有本机库需完整且迁移版本匹配；先备份、显式迁移，不覆盖原库")
    if profile == "local-real":
        from eyeguide.operations.assets import asset_path, require_ai_runtime
        check("independent_ai_environment", require_ai_runtime, "使用按V2锁文件安装AI依赖的独立解释器")
        from eyeguide.adapters.depth_anything import DepthConfig
        from eyeguide.adapters.paddle_blind_road import BlindRoadConfig
        from eyeguide.entrypoints.api.vision_config import VisionConfig, warmup_shapes_from_environment, parallel_auxiliary_from_environment
        vision = VisionConfig("yolo", os.environ.get("EYEGUIDE_YOLO_WEIGHTS", str(asset_path("obstacles"))), os.environ.get("EYEGUIDE_MODEL_DEVICE", "cpu"),
            blind_road=BlindRoadConfig(os.environ.get("EYEGUIDE_BLIND_ROAD_WEIGHTS", str(asset_path("blind_weights"))),
                os.environ.get("EYEGUIDE_BLIND_ROAD_CONFIG", str(asset_path("blind_config"))),
                os.environ.get("EYEGUIDE_PADDLESEG_ROOT", str(asset_path("paddleseg")))),
            depth=DepthConfig(os.environ.get("EYEGUIDE_DEPTH_MODEL_DIR", str(asset_path("depth"))), device=os.environ.get("EYEGUIDE_MODEL_DEVICE", "cpu"),
                              max_input_edge=int(os.environ.get("EYEGUIDE_DEPTH_MAX_INPUT_EDGE", "0"))),
            warmup=True, warmup_shapes=warmup_shapes_from_environment())
        vision = replace(vision, parallel_auxiliary=parallel_auxiliary_from_environment(vision.blind_road, vision.depth))
    if vision and vision.backend not in ("fake", "process-fake"):
        assets, modules = [], ["numpy"]
        if vision.backend == "yolo":
            assets.append(("yolo_weights", Path(vision.weights))); modules += ["ultralytics", "torch", "torchvision", "cv2"]
        if vision.blind_road:
            assets += [("blind_road_weights", Path(vision.blind_road.weights)), ("blind_road_config", Path(vision.blind_road.config)),
                       ("paddleseg_source", Path(vision.blind_road.source_root) / "paddleseg/__init__.py")]
            modules += ["paddle", "yaml", "cv2"]
        if vision.depth:
            assets += [("depth_" + name, Path(vision.depth.model_dir) / name) for name in ("config.json", "preprocessor_config.json", "model.safetensors")]
            modules += ["torch", "transformers", "safetensors"]
        for name, path in assets:
            check("model_asset:" + name, lambda path=path: require(path.is_file()),
                  "配置已批准的独立模型/配套配置或PaddleSeg源码；不自动下载模型")
        for module in sorted(set(modules)):
            check("dependency:" + module, lambda module=module: require(importlib.util.find_spec(module)),
                  "在项目独立环境安装锁定的可选 AI 依赖；预检不会安装")
    return {"profile": profile, "run_dir": str(root), "host": host, "port": port, "checks": checks,
            "ready_to_launch": all(item["ok"] for item in checks) and (profile != "production" or check_connections),
            "network_checks": check_connections if profile == "production" else "local_only",
            "model_readiness": "checked_after_load_and_warmup_via_readyz", "lock_sha256": sha256(PROJECT / "uv.lock")}
