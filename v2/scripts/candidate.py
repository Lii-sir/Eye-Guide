"""整合本机候选：复用PG/Keycloak/真实工厂/预检/诊断；只操作本次新建的私有目录。"""

import argparse
import asyncio
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import secrets
import socket
import ssl
import sys
import time
from types import SimpleNamespace
from urllib.parse import urlencode
from urllib.parse import urlsplit, parse_qs
from uuid import UUID, uuid4

from run_real_demo import PROJECT, REPOSITORY, attach_ai_environment


def write_json(path, value):
    temporary = path.with_suffix(".pending")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)


def record(root):
    root = root.resolve()
    if not root.is_relative_to((PROJECT/".local/candidates").resolve()):
        raise ValueError("只操作v2/.local/candidates中的候选目录")
    data = json.loads((root/"candidate.json").read_text(encoding="utf-8"))
    if data.get("format") != 1 or data.get("run_dir") != str(root):
        raise ValueError("不是本项目候选运行目录")
    for key in ("api_base", "issuer"):
        if key in data:
            address = urlsplit(data[key])
            if (address.scheme != "https" or address.hostname not in ("localhost", "127.0.0.1")
                    or address.username is not None or address.password is not None or address.query or address.fragment):
                raise ValueError("候选控制不连接非回环目标")
    return data


def configure(args, root, api_port):
    from eyeguide.operations.deployment import load_configuration
    load_configuration(args.config)
    path_keys = ("AI_PYTHON", "YOLO_WEIGHTS", "BLIND_ROAD_WEIGHTS", "BLIND_ROAD_CONFIG", "PADDLESEG_ROOT", "DEPTH_MODEL_DIR")
    for name in path_keys:
        key = "EYEGUIDE_"+name
        path = Path(os.environ[key])
        os.environ[key] = str((REPOSITORY/path).resolve() if not path.is_absolute() else path.resolve())
    attach_ai_environment(Path(os.environ["EYEGUIDE_AI_PYTHON"]))
    from run_service import configure_runtime
    configure_runtime(root)
    # 覆盖本进程继承的外部目标；候选不接受已有数据库/issuer/监听地址。
    os.environ.update(EYEGUIDE_RUN_DIR=str(root), EYEGUIDE_HOST="127.0.0.1", EYEGUIDE_PORT=str(api_port),
        EYEGUIDE_DATABASE_URL="", EYEGUIDE_OIDC_ISSUER="", EYEGUIDE_OIDC_JWKS_URL="",
        EYEGUIDE_OIDC_AUDIENCE="eyeguide-api", EYEGUIDE_TLS_CERT="", EYEGUIDE_TLS_KEY="")
    from eyeguide.entrypoints.replay_obstacles import file_sha256
    for variable, file in (("MODEL_VERSION", Path(os.environ["EYEGUIDE_YOLO_WEIGHTS"])),
                           ("BLIND_ROAD_VERSION", Path(os.environ["EYEGUIDE_BLIND_ROAD_WEIGHTS"])),
                           ("DEPTH_VERSION", Path(os.environ["EYEGUIDE_DEPTH_MODEL_DIR"])/"model.safetensors")):
        if file.is_file(): os.environ["EYEGUIDE_"+variable] = "sha256:"+file_sha256(file)[:16]
    from eyeguide.operations.deployment import preflight
    dependency = preflight("production", check_connections=False)
    required = [item for item in dependency["checks"] if item["name"].startswith(("dependency:", "model_asset:"))
                or item["name"] in ("python", "vision_configuration", "production_real_backend", "worker_policy", "instance_lease_policy")]
    required.extend({"name": "tool:"+name, "ok": path.is_file()} for name, path in (
        ("java", args.java), ("keycloak", args.keycloak/"lib/quarkus-run.jar"),
        *((name, args.pg_bin/(name+(".exe" if os.name == "nt" else ""))) for name in ("postgres", "pg_ctl", "initdb"))))
    write_json(root/"dependencies.json", {"checks": required, "scope": "shared_preflight_assets_not_readiness"})
    if not all(item["ok"] for item in required): raise RuntimeError("候选资产/依赖检查未通过，见dependencies.json")
    from eyeguide.entrypoints.api.vision_config import VisionConfig
    vision = VisionConfig.from_environment()
    if not (vision.backend == "yolo" and vision.depth and vision.blind_road and vision.fusion and vision.fusion.enabled):
        raise ValueError("本候选要求三模型和融合；不自动回退Fake")


def databases(cluster):
    from psycopg import sql
    from alembic import command
    from alembic.config import Config
    from eyeguide.operations.backup import pg_connect
    from eyeguide.adapters.identity_store import IdentityDatabase
    from verify_postgres import grant_app
    roles = {name: ("eg_"+name+"_"+uuid4().hex[:8], secrets.token_urlsafe(32)) for name in ("migrate", "app", "idp")}
    source, identity = "eg_candidate_"+uuid4().hex[:10], "eg_identity_"+uuid4().hex[:10]
    with pg_connect(cluster.url(cluster.bootstrap, cluster.password, "postgres")) as admin:
        for role, password in roles.values():
            admin.execute(sql.SQL("CREATE ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION PASSWORD {}").format(
                sql.Identifier(role), sql.Literal(password)))
        for name, role in ((source, roles["migrate"][0]), (identity, roles["idp"][0])):
            admin.execute(sql.SQL("CREATE DATABASE {} OWNER {} TEMPLATE template0").format(sql.Identifier(name), sql.Identifier(role)))
    migration_url = cluster.url(*roles["migrate"], source)
    database = IdentityDatabase(migration_url)
    try:
        config = Config(str(PROJECT/"alembic.ini"))
        with database.engine.begin() as connection:
            config.attributes["connection"] = connection; command.upgrade(config, "head")
    finally: database.close()
    with pg_connect(migration_url) as connection: grant_app(connection, source, roles["app"][0])
    with pg_connect(cluster.url(*roles["idp"], identity)) as connection:
        connection.execute(sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(sql.Identifier(identity)))
        connection.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
    jdbc = f"jdbc:postgresql://127.0.0.1:{cluster.port}/{identity}?"+urlencode(
        {"sslmode": "verify-full", "sslrootcert": cluster.ca.as_posix()})
    idp_env = {"KC_DB": "postgres", "KC_DB_URL": jdbc, "KC_DB_USERNAME": roles["idp"][0], "KC_DB_PASSWORD": roles["idp"][1]}
    return cluster.url(*roles["app"], source), idp_env


async def verify(state, root, credentials, emit):
    import httpx
    from sqlalchemy import URL
    from eyeguide.operations.backup import pg_connect
    private_idp = json.loads((root/"idp-private.json").read_text(encoding="utf-8"))
    jdbc = urlsplit(private_idp["KC_DB_URL"].removeprefix("jdbc:"))
    assert jdbc.hostname == "127.0.0.1"
    options = {key: value[0] for key, value in parse_qs(jdbc.query).items()}
    idp_url = URL.create("postgresql+psycopg", username=private_idp["KC_DB_USERNAME"], password=private_idp["KC_DB_PASSWORD"],
        host=jdbc.hostname, port=jdbc.port, database=jdbc.path.lstrip("/"), query=options).render_as_string(hide_password=False)
    with pg_connect(idp_url) as connection:
        assert connection.execute("SELECT 1 FROM realm WHERE name=%s", ("eyeguide-test",)).fetchone()
        assert connection.execute("SELECT count(*) FROM user_entity").fetchone()[0] > 0
    from verify_oidc import authorize
    from verify_fault_recovery import Stream
    from websockets.exceptions import ConnectionClosed
    context = ssl.create_default_context(cafile=state["api_ca"])
    idp_context = ssl.create_default_context(cafile=state["idp_ca"])
    async with httpx.AsyncClient(verify=idp_context, trust_env=False, timeout=15, follow_redirects=False) as agent:
        discovery = (await agent.get(state["issuer"]+"/.well-known/openid-configuration")).json()
        assert discovery["issuer"] == state["issuer"]
        tokens = await authorize(agent, discovery, "eyeguide-android", state["test_redirect"],
            credentials["username"], credentials["password"])
    async with httpx.AsyncClient(base_url=state["api_base"], verify=context, trust_env=False, timeout=15) as api:
        auth = {"Authorization": "Bearer "+tokens["access_token"]}
        assert (await api.get("/api/v2/me", headers=auth)).status_code == 200
        response = await api.post("/api/v2/devices", headers=auth, json={"installation_id": str(uuid4()),
            "label": "candidate-replay", "app_version": "candidate"})
        assert response.status_code == 200
        stream = await Stream().open(api, auth, SimpleNamespace(base=state["api_base"]), context, response.json()["device_id"])
        outcomes = []
        try:
            sources = [REPOSITORY/"v1/.venv/Lib/site-packages/ultralytics/assets/bus.jpg",
                REPOSITORY/"v1/datasets/blind_road_paddleseg/images/val/-_-_71_005_jpeg_jpg.rf.246c07c2774a6810477993017494476e.jpg"]
            for index, source in enumerate(sources):
                await stream.frame(source)
                result = await stream.receive()
                assert result["type"] == "frame.result" and result["frame_id"] == stream.frame_id
                assert result["status"] in ("ok", "expired")
                assert all(obj["distance_meters"] is None for obj in result["detections"])
                age = (time.monotonic()-stream.captured)*1000
                timely = result["status"] == "ok" and age <= 500
                if result["status"] != "ok" or result["risk"]["status"] != "observed":
                    assert result["speech"] is None and result["hazard_level"] == "unknown"
                outcomes.append({"sample": index, "status": result["status"], "risk": result["risk"]["status"],
                    "detections": len(result["detections"]), "model_versions": state["model_versions"],
                    "encoded_to_result_ms": round(age, 2), "timely": timely})
            stream.sequence += 1
            await stream.ws.send(json.dumps({**stream.envelope, "seq": stream.sequence, "type": "session.stop", "reason": "user_stop"}))
            message = await stream.receive()
            assert message["type"] == "session.stopped"
            try:
                while True:
                    assert (await stream.receive())["type"] != "frame.result"
            except ConnectionClosed: pass
        finally: await stream.ws.close()
        summary = (await api.get(f"/api/v2/assist-sessions/{stream.session}", headers=auth)).json()
        assert summary["state"] == "ended" and summary["end_reason"] == "user_stop"
        result = {"integration": "passed", "identity": "real_keycloak", "database": "real_postgresql", "idp_postgres_verified": True,
            "perception": "real_three_models", "session": stream.session, "frames": outcomes, "summary": summary["summary"],
            "ttl_ms": 500, "all_frames_timely": all(row["timely"] for row in outcomes), "android_verified": False}
        write_json(root/"verification.json", result)
        emit("integration_verified", {"timely_frames": sum(row["timely"] for row in outcomes), "frames": len(outcomes)})
        return stream.session


async def start(args, root):
    from verify_postgres import Cluster
    from verify_oidc import Keycloak, realm, port
    state = {"format": 1, "run_id": uuid4().hex, "run_dir": str(root), "supervisor_pid": os.getpid(),
        "phase": "preparing", "result": "pending", "profile": "local_candidate_not_production"}
    def emit(phase, extra=None):
        state.update(phase=phase)
        if extra: state.update(extra)
        write_json(root/"candidate.json", state)
        print(json.dumps({"phase": phase, **(extra or {}), "run_dir": str(root)}, ensure_ascii=False), flush=True)
    def requested(): return (root/"stop.request").exists()
    cluster = None; idp = None; app = None; server = None; serving = None
    listener = None; session_id = None; app_url = None; failed = None; cleanup_errors = []
    try:
        emit("checking_dependencies")
        api_port = port()
        configure(args, root, api_port)
        if requested(): return
        pg_root = root/"postgres"; pg_root.mkdir()
        cluster = Cluster(pg_root, args.pg_bin.resolve())
        cluster.start()
        app_url, idp_settings = databases(cluster)
        emit("postgres_ready")
        if requested(): return
        idp_root = root/"idp"; idp_root.mkdir()
        credentials = {"username": "synthetic-"+uuid4().hex[:8], "password": secrets.token_urlsafe(32)}
        write_json(root/"synthetic-user.json", credentials)
        redirect, logout = f"https://localhost:{port()}/callback", f"https://localhost:{port()}/logout"
        representation = realm(redirect, logout, **credentials)
        representation["accessTokenLifespan"] = 120
        representation["clients"] = [item for item in representation["clients"] if item["clientId"] in ("eyeguide-api", "eyeguide-android")]
        realm_file = idp_root/"realm.json"; write_json(realm_file, representation)
        idp = Keycloak(idp_root, args, realm_file, database_settings=idp_settings)
        await idp.start()
        realm_file.unlink()
        emit("identity_ready", {"issuer": idp.issuer, "idp_ca": str(idp.ca), "test_redirect": redirect})
        if requested(): return
        from run_fake_demo import prepare_tls
        api_root = root/"api"; api_root.mkdir()
        api_ca, cert, key = prepare_tls(api_root)
        os.environ.update(EYEGUIDE_DATABASE_URL=app_url, EYEGUIDE_OIDC_ISSUER=idp.issuer,
            EYEGUIDE_OIDC_JWKS_URL=idp.issuer+"/protocol/openid-connect/certs", EYEGUIDE_OIDC_CA_FILE=str(idp.ca),
            EYEGUIDE_TLS_CERT=str(cert), EYEGUIDE_TLS_KEY=str(key), EYEGUIDE_DIAGNOSTICS_FILE=str(api_root/"diagnostics.json"))
        # 私有配置不进入candidate.json/标准输出；保留供运维审查，不自动复用既有运行目录。
        # 仅持久化本入口实际消费的键，不把调用者整个EYEGUIDE命名空间复制进来。
        names = {line.split("=", 1)[0].strip() for line in args.config.read_text(encoding="utf-8-sig").splitlines()
                 if line.strip() and not line.lstrip().startswith("#") and "=" in line}
        names.update("EYEGUIDE_"+suffix for suffix in ("RUN_DIR", "HOST", "PORT", "DATABASE_URL", "OIDC_ISSUER",
            "OIDC_JWKS_URL", "OIDC_CA_FILE", "OIDC_AUDIENCE", "TLS_CERT", "TLS_KEY", "DIAGNOSTICS_FILE",
            "MODEL_VERSION", "BLIND_ROAD_VERSION", "DEPTH_VERSION"))
        if os.environ.get("EYEGUIDE_NAVIGATION_PROVIDER") == "amap":
            names.update(("EYEGUIDE_AMAP_WEB_API_KEY", "EYEGUIDE_AMAP_SIGNING_SECRET"))
        private = {key: os.environ[key] for key in names if key in os.environ}
        (root/"service.env").write_text("\n".join(k+"="+v for k, v in sorted(private.items()))+"\n", encoding="utf-8")
        write_json(root/"idp-private.json", idp_settings)
        from eyeguide.operations.deployment import preflight
        checks = preflight("production")
        write_json(root/"preflight.json", checks)
        if not checks["ready_to_launch"]: raise RuntimeError("共享预检未通过，见preflight.json")
        emit("preflight_passed")
        if requested(): return
        import uvicorn
        from eyeguide.entrypoints.api.v2_app import create_app
        navigation = None
        if args.map_demo:
            if os.environ.get("EYEGUIDE_NAVIGATION_PROVIDER") != "disabled": raise ValueError("地图Demo与真实地图配置不能混用")
            from eyeguide.adapters.amap_walking import DemoWalking
            from eyeguide.application.navigation_service import NavigationService
            from eyeguide.adapters.fake import SystemClock
            navigation = NavigationService(DemoWalking(), SystemClock())
        app = create_app(navigation_service=navigation)
        listener = socket.socket(); listener.bind(("127.0.0.1", api_port))
        server = uvicorn.Server(uvicorn.Config(app, access_log=False, log_level="warning", ws="websockets-sansio",
            timeout_graceful_shutdown=10,
            ssl_certfile=str(cert), ssl_keyfile=str(key)))
        serving = asyncio.create_task(server.serve(sockets=[listener]))
        emit("loading_models")
        deadline = time.monotonic()+150
        while not server.started:
            if serving.done() or time.monotonic() > deadline: raise RuntimeError("API/模型启动未完成")
            if requested(): raise asyncio.CancelledError()
            await asyncio.sleep(.1)
        if not app.state.inference_worker.is_ready: raise RuntimeError("模型未就绪")
        emit("ready", {"api_base": "https://localhost:"+str(api_port), "api_ca": str(api_ca),
            "model_versions": app.state.inference_worker.model_versions_snapshot(),
            "model_startup": app.state.inference_worker.startup_timings,
            "map_mode": "explicit_demo" if args.map_demo else
                "amap_configured_not_verified" if os.environ.get("EYEGUIDE_NAVIGATION_PROVIDER") == "amap" else "disabled"})
        if args.verify:
            session_id = await verify(state, root, credentials, emit)
            emit("ready", {"verification": "passed"})
        while not requested() and not serving.done(): await asyncio.sleep(.25)
        if serving.done(): await serving
        state["result"] = "completed"
    except asyncio.CancelledError:
        state["result"] = "cancelled"
    except Exception as error:
        failed = type(error).__name__
        emit("failed", {"error_type": failed, "result": "failed"})
    finally:
        try: emit("stopping")
        except OSError: pass  # 元数据写失败也继续关闭直接拥有的服务。
        if server: server.should_exit = True
        if serving:
            try:
                if not server.started and not serving.done(): serving.cancel()
                await asyncio.wait_for(serving, 25)
            except asyncio.CancelledError: pass
            except Exception as error: cleanup_errors.append(type(error).__name__)
        if listener: listener.close()
        try:
            if session_id is None and (root/"verification.json").is_file():
                verified = json.loads((root/"verification.json").read_text(encoding="utf-8"))
                if verified.get("integration") == "passed": session_id = verified["session"]
        except (OSError, ValueError, KeyError): cleanup_errors.append("VERIFICATION_METADATA_UNAVAILABLE")
        if session_id and app_url and cluster and cluster.running:
            try:
                from eyeguide.operations.backup import pg_connect
                with pg_connect(app_url) as connection:
                    row = connection.execute("SELECT state,frames_received,frames_processed FROM assist_sessions WHERE id=%s", (UUID(session_id),)).fetchone()
                assert row == ("ended", 2, 2)
                state["postgres_summary_persisted"] = True
            except Exception as error: cleanup_errors.append(type(error).__name__)
        if idp:
            try: idp.close()
            except Exception as error: cleanup_errors.append(type(error).__name__)
        if cluster:
            try: cluster.stop()
            except Exception as error: cleanup_errors.append(type(error).__name__)
        for temporary in (root/"synthetic-user.json", root/"idp/realm.json"):
            try: temporary.unlink(missing_ok=True)
            except OSError: cleanup_errors.append("PRIVATE_FILE_CLEANUP_FAILED")
        emit("stopped" if not cleanup_errors else "cleanup_incomplete", {"cleanup_errors": cleanup_errors,
            "owned_services_stopped": not cleanup_errors})
    return 1 if failed or cleanup_errors else 0


def control(args):
    root = args.run_dir.resolve(); state = record(root)
    if args.action == "verify":
        if state["phase"] != "ready": raise RuntimeError("候选尚未就绪")
        values = {}
        for line in (root/"service.env").read_text(encoding="utf-8").splitlines():
            key, separator, value = line.partition("=")
            if separator: values[key] = value
        attach_ai_environment(Path(values["EYEGUIDE_AI_PYTHON"]))
        def emit(phase, extra=None): print(json.dumps({"phase": phase, **(extra or {})}, ensure_ascii=False))
        asyncio.run(verify(state, root, json.loads((root/"synthetic-user.json").read_text(encoding="utf-8")), emit))
        return 0
    if args.action == "stop":
        if state["phase"] != "stopped":
            write_json(root/"stop.request", {"run_id": state["run_id"]})
            deadline = time.monotonic()+45
            while time.monotonic() < deadline:
                state = record(root)
                if state["phase"] in ("stopped", "cleanup_incomplete"): break
                time.sleep(.2)
        print(json.dumps({"phase": state["phase"], "confirmed_stopped": state["phase"] == "stopped", "result": state["result"]}))
        return 0 if state["phase"] == "stopped" else 1
    if state["phase"] == "ready":
        from diagnose_service import main as diagnose
        output = io.StringIO()
        with redirect_stdout(output):
            code = diagnose(["--base-url", state["api_base"], "--ca", state["api_ca"],
                "--snapshot-file", str(root/"api/diagnostics.json")])
        async def identity_status():
            import httpx
            async with httpx.AsyncClient(verify=ssl.create_default_context(cafile=state["idp_ca"]), trust_env=False, timeout=3) as client:
                response = await client.get(state["issuer"]+"/.well-known/openid-configuration")
                return response.status_code == 200 and response.json().get("issuer") == state["issuer"]
        try: identity_ready = asyncio.run(identity_status())
        except Exception: identity_ready = False
        verification = None
        if (root/"verification.json").is_file():
            value = json.loads((root/"verification.json").read_text(encoding="utf-8"))
            verification = {"integration": value["integration"], "all_frames_timely": value["all_frames_timely"],
                "idp_postgres_verified": value["idp_postgres_verified"], "frames": len(value["frames"])}
        print(json.dumps({"candidate": state, "verification": verification, "identity_ready": identity_ready,
            "diagnostics": json.loads(output.getvalue())}, ensure_ascii=False))
        return code if identity_ready else 1
    print(json.dumps(state, ensure_ascii=False))
    return 0 if state["phase"] == "stopped" else 1


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"): stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("start", "status", "stop", "verify"))
    parser.add_argument("--run-dir", type=Path)
    parser.add_argument("--config", type=Path, default=PROJECT/"deploy/candidate.env.example")
    parser.add_argument("--pg-bin", type=Path, default=PROJECT/".local/postgresql/17.12-4/runtime/pgsql/bin")
    parser.add_argument("--keycloak", type=Path, default=PROJECT/".local/oidc-tools/keycloak-26.8.4/runtime/keycloak-26.8.4")
    parser.add_argument("--java", type=Path, default=PROJECT/".local/oidc-tools/java-25.0.5.1_2/runtime/jdk-25.0.5.1+2/bin/java.exe")
    parser.add_argument("--verify", action="store_true", help="就绪后一次Code+PKCE/PG/两帧回放/停止；仍运行至stop或Ctrl+C")
    parser.add_argument("--map-demo", action="store_true", help="显式模拟路线，与真实高德分开")
    args = parser.parse_args()
    try:
        if args.action != "start":
            if not args.run_dir: parser.error("status/stop需要明确--run-dir")
            raise SystemExit(control(args))
        root = (args.run_dir or PROJECT/".local/candidates"/uuid4().hex[:10]).resolve()
        if root.exists() or not root.is_relative_to((PROJECT/".local/candidates").resolve()): parser.error("start只接受新的项目候选目录")
        from verify_postgres import private_directory
        private_directory(root)
        raise SystemExit(asyncio.run(start(args, root)))
    except KeyboardInterrupt: raise SystemExit(130)
    except Exception as error:
        print(json.dumps({"result": "failed", "error_type": type(error).__name__})); raise SystemExit(1)
