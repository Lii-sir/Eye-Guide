"""恢复意外退出的既有本机候选，保留手机已信任的CA、端口、账户及PG数据。"""

import argparse
import asyncio
from contextlib import contextmanager
import json
import os
from pathlib import Path
import socket
import subprocess
import time
from types import SimpleNamespace
from urllib.parse import urlsplit

from candidate import PROJECT, record, write_json


@contextmanager
def exclusive(root):
    """进程退出自动释放锁；崩溃后不遗留需人工删除的锁状态。"""
    record(root)  # 在写锁文件前校验项目目录边界。
    import msvcrt
    with (root/"resume.lock").open("a+b") as stream:
        if stream.tell() == 0:
            stream.write(b"0"); stream.flush()
        stream.seek(0)
        msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        try: yield
        finally:
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)


async def resume(root):
    state = record(root)
    state.update(result="pending", previous_cleanup_errors=state.pop("cleanup_errors", []))
    if state.get("profile") != "local_candidate_not_production":
        raise ValueError("local candidate required")
    if state.get("map_mode") == "explicit_demo":
        raise ValueError("this recovery entry only restores real-map/disabled candidates")
    # 必须是旧资产完整的项目候选；prepare_tls只允许复用完整且未过期的证书。
    from run_fake_demo import prepare_tls
    for folder in ("api", "idp"):
        if not all((root/folder/name).is_file() for name in ("ca.crt", "server.crt", "server.key")):
            raise ValueError("existing TLS assets required")
        prepare_tls(root/folder)
    values = dict(line.split("=", 1) for line in (root/"service.env").read_text(encoding="utf-8").splitlines()
                  if line and not line.startswith("#") and "=" in line)
    from sqlalchemy.engine import make_url
    database = make_url(values["EYEGUIDE_DATABASE_URL"])
    private_idp = json.loads((root/"idp-private.json").read_text(encoding="utf-8"))
    jdbc = urlsplit(private_idp["KC_DB_URL"].removeprefix("jdbc:"))
    if database.host != "127.0.0.1" or jdbc.hostname != database.host or jdbc.port != database.port:
        raise ValueError("only this candidate's loopback PostgreSQL is allowed")
    api_port = urlsplit(state["api_base"]).port
    if str(api_port) != values["EYEGUIDE_PORT"] or values["EYEGUIDE_OIDC_ISSUER"] != state["issuer"]:
        raise ValueError("candidate addresses changed")
    # 端口被占用时不接管、不杀进程；拒绝重复启动另一套API/IdP。
    for number in (api_port, urlsplit(state["issuer"]).port):
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", number))
    if (root/"stop.request").exists():
        raise ValueError("stop was explicitly requested; operator review required")
    os.environ.update(values)
    from run_real_demo import attach_ai_environment
    attach_ai_environment(Path(values["EYEGUIDE_AI_PYTHON"]))
    from run_service import configure_runtime
    configure_runtime(root)
    binaries = PROJECT/".local/postgresql/17.12-4/runtime/pgsql/bin"
    pg_started = False
    idp = server = serving = listener = None

    def emit(phase):
        state.update(phase=phase, supervisor_pid=os.getpid())
        write_json(root/"candidate.json", state)
        print(json.dumps({"phase": phase, "existing_assets_reused": True}), flush=True)

    def pg(arguments):
        with (root/"postgres/resume.log").open("ab") as output:
            return subprocess.run([str(binaries/"pg_ctl.exe"), *arguments, "-D", str(root/"postgres/data")],
                stdout=output, stderr=subprocess.STDOUT, timeout=30,
                env={key: value for key, value in os.environ.items() if not key.startswith("PG")},
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0).returncode

    result = 1
    cleanup_errors = []
    try:
        emit("resuming")
        status = pg(["status"])
        if status == 3:
            if pg(["start", "-w", "-t", "20", "-l", str(root/"postgres/postgres.log")]):
                raise RuntimeError("POSTGRES_RESUME_FAILED")
            pg_started = True
        elif status != 0:
            raise RuntimeError("POSTGRES_STATUS_FAILED")
        from eyeguide.operations.backup import pg_connect
        pid_lines = (root/"postgres/data/postmaster.pid").read_text(encoding="utf-8").splitlines()
        if Path(pid_lines[1]).resolve() != (root/"postgres/data").resolve() or int(pid_lines[3]) != database.port:
            raise ValueError("PostgreSQL directory/port mismatch")
        with pg_connect(values["EYEGUIDE_DATABASE_URL"]) as connection:
            assert connection.execute("SELECT current_database()").fetchone()[0] == database.database
            assert connection.execute("SHOW listen_addresses").fetchone()[0] == "127.0.0.1"
        from verify_oidc import Keycloak
        idp = Keycloak.reopen(root/"idp", SimpleNamespace(
            keycloak=PROJECT/".local/oidc-tools/keycloak-26.8.4/runtime/keycloak-26.8.4",
            java=PROJECT/".local/oidc-tools/java-25.0.5.1_2/runtime/jdk-25.0.5.1+2/bin/java.exe"),
            state["issuer"], database_settings=private_idp)
        await idp.start()
        from eyeguide.operations.deployment import preflight
        if not preflight("production")["ready_to_launch"]:
            raise RuntimeError("PREFLIGHT_FAILED")
        import uvicorn
        from eyeguide.entrypoints.api.v2_app import create_app
        app = create_app()
        listener = socket.socket(); listener.bind(("127.0.0.1", api_port))
        server = uvicorn.Server(uvicorn.Config(app, access_log=False, log_level="warning", ws="websockets-sansio",
            timeout_graceful_shutdown=10,
            ssl_certfile=values["EYEGUIDE_TLS_CERT"], ssl_keyfile=values["EYEGUIDE_TLS_KEY"]))
        serving = asyncio.create_task(server.serve(sockets=[listener]))
        emit("loading_models")
        deadline = time.monotonic()+150
        while not server.started:
            if serving.done() or time.monotonic() > deadline:
                raise RuntimeError("API_STARTUP_FAILED")
            await asyncio.sleep(.1)
        if not app.state.inference_worker.is_ready:
            raise RuntimeError("MODEL_NOT_READY")
        state["model_startup"] = app.state.inference_worker.startup_timings
        emit("ready")
        while not (root/"stop.request").exists() and not serving.done():
            await asyncio.sleep(.25)
        if serving.done(): await serving
        result = 0
    finally:
        emit("stopping")
        if server: server.should_exit = True
        if serving:
            try: await asyncio.wait_for(serving, 25)
            except asyncio.CancelledError: pass
            except Exception: cleanup_errors.append("API_STOP_FAILED")
        if listener: listener.close()
        if idp:
            try: idp.close()
            except Exception: cleanup_errors.append("IDP_STOP_FAILED")
        if pg_started:
            try:
                if pg(["stop", "-m", "fast", "-w", "-t", "20"]):
                    cleanup_errors.append("PG_STOP_FAILED")
            except Exception: cleanup_errors.append("PG_STOP_FAILED")
        state.update(result="completed" if result == 0 else "failed", cleanup_errors=cleanup_errors)
        emit("stopped" if not cleanup_errors else "cleanup_incomplete")
    return 1 if cleanup_errors else result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, required=True)
    args = parser.parse_args()
    try:
        with exclusive(args.run_dir.resolve()):
            raise SystemExit(asyncio.run(resume(args.run_dir.resolve())))
    except KeyboardInterrupt: raise SystemExit(130)
    except Exception as error:
        print(json.dumps({"result": "failed", "error_type": type(error).__name__}), flush=True)
        raise SystemExit(1)
