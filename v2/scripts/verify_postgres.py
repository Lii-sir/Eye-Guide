"""项目隔离PostgreSQL实测；新库/短期角色、真实TLS、迁移/API/中断恢复及独立恢复。"""

import argparse
import asyncio
import csv
import io
import json
import os
from pathlib import Path
import secrets
import socket
import ssl
import subprocess
import sys
import threading
import time
from uuid import uuid4

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT/"src"))
sys.dont_write_bytecode = True
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"


def private_directory(path):
    path.mkdir(parents=True)
    if os.name == "nt":
        result = subprocess.run(["whoami", "/user", "/fo", "csv", "/nh"], capture_output=True, check=True)
        sid = next(row[1] for row in csv.reader(io.StringIO(result.stdout.decode("utf-8", errors="replace")))
                   if len(row) == 2 and row[1].startswith("S-1-"))
        result = subprocess.run(["icacls", str(path), "/inheritance:r", "/grant:r", "*"+sid+":(OI)(CI)F"], capture_output=True)
        if result.returncode: raise RuntimeError("project private ACL failed")
    else:
        path.chmod(0o700)


class Cluster:
    def __init__(self, root, binaries):
        self.root, self.bin = root, binaries
        self.data, self.running = root/"data", False
        self.bootstrap = "eg_boot_"+uuid4().hex[:10]
        self.password = secrets.token_urlsafe(32)
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0)); self.port = listener.getsockname()[1]
        from run_fake_demo import prepare_tls
        self.ca, cert, key = prepare_tls(root)
        password_file = root/"initdb-password"
        password_file.write_text(self.password+"\n", encoding="utf-8")
        password_file.chmod(0o600)
        try:
            self.tool("initdb", ["--pgdata="+str(self.data), "--username="+self.bootstrap,
                "--pwfile="+str(password_file), "--auth-host=scram-sha-256", "--auth-local=scram-sha-256",
                "--encoding=UTF8", "--locale=C", "--no-instructions"])
        finally:
            password_file.unlink()
        settings = [
            "listen_addresses = '127.0.0.1'", f"port = {self.port}", "max_connections = 25", "shared_buffers = '32MB'",
            "password_encryption = 'scram-sha-256'", "ssl = on",
            "ssl_cert_file = '"+cert.as_posix().replace("'", "''")+"'",
            "ssl_key_file = '"+key.as_posix().replace("'", "''")+"'",
            "log_statement = 'none'", "log_min_error_statement = 'panic'",
            "log_connections = off", "log_disconnections = off"]
        with (self.data/"postgresql.conf").open("a", encoding="utf-8") as stream:
            stream.write("\n"+"\n".join(settings)+"\n")
        (self.data/"pg_hba.conf").write_text("hostssl all all 127.0.0.1/32 scram-sha-256\n"
            "host all all 0.0.0.0/0 reject\nhost all all ::0/0 reject\n", encoding="utf-8")

    def tool(self, name, arguments, timeout=30):
        executable = self.bin/(name+(".exe" if os.name == "nt" else ""))
        environment = {key: value for key, value in os.environ.items() if not key.startswith("PG")}
        # Windows后台服务可能继承stdout句柄；用普通文件，避免PIPE等不到EOF而挂起。
        output_path = self.root/(name+"-"+uuid4().hex[:8]+".output.log")
        with output_path.open("w+b") as output:
            result = subprocess.run([str(executable), *arguments], stdout=output, stderr=subprocess.STDOUT,
                env=environment, timeout=timeout, creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
            output.seek(0)
            message = output.read().decode("utf-8", errors="replace").replace(self.password, "[REDACTED]").replace(self.bootstrap, "[BOOTSTRAP]")
            output.seek(0); output.truncate(); output.write(message.encode("utf-8")); output.flush()
        if result.returncode: raise RuntimeError("portable PostgreSQL tool failed: "+name)
        return message

    def start(self):
        self.tool("pg_ctl", ["start", "-D", str(self.data), "-l", str(self.root/"postgres.log"), "-w", "-t", "20"])
        self.running = True
        from eyeguide.operations.backup import pg_connect
        with pg_connect(self.url(self.bootstrap, self.password, "postgres")) as connection:
            actual = Path(connection.execute("SHOW data_directory").fetchone()[0]).resolve()
            assert actual == self.data.resolve(), "refuse unrelated PostgreSQL"
            assert connection.execute("SHOW listen_addresses").fetchone()[0] == "127.0.0.1"
            assert connection.execute("SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid()").fetchone()[0]

    def stop(self):
        if self.running or (self.data/"postmaster.pid").exists():
            self.tool("pg_ctl", ["stop", "-D", str(self.data), "-m", "fast", "-w", "-t", "20"])
            self.running = False

    def url(self, role, password, database):
        from sqlalchemy import URL
        return URL.create("postgresql+psycopg", username=role, password=password, host="127.0.0.1", port=self.port,
            database=database, query={"sslmode": "verify-full", "sslrootcert": self.ca.as_posix(), "connect_timeout": "2"}).render_as_string(hide_password=False)


def grant_app(connection, database, app):
    from psycopg import sql
    connection.execute(sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(sql.Identifier(database)))
    connection.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(sql.Identifier(database), sql.Identifier(app)))
    connection.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
    connection.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(sql.Identifier(app)))
    connection.execute(sql.SQL("GRANT SELECT,INSERT,UPDATE,DELETE ON ALL TABLES IN SCHEMA public TO {}").format(sql.Identifier(app)))
    connection.execute(sql.SQL("REVOKE INSERT,UPDATE,DELETE ON alembic_version FROM {}").format(sql.Identifier(app)))


def check_app_privileges(url):
    from eyeguide.operations.backup import pg_connect
    from psycopg.errors import InsufficientPrivilege
    with pg_connect(url) as connection:
        flags = connection.execute("SELECT rolsuper,rolcreatedb,rolcreaterole,rolreplication FROM pg_roles WHERE rolname=current_user").fetchone()
        assert flags == (False, False, False, False)
        try:
            connection.execute("CREATE TABLE public.must_not_create(id integer)")
        except InsufficientPrivilege:
            return True
        raise AssertionError("application role unexpectedly has DDL")


async def api_check(http, context, base, auth):
    from websockets.asyncio.client import connect
    from eyeguide.contracts.models import ServerMessage
    assert (await http.get("/api/v2/me", headers=auth)).status_code == 200
    response = await http.post("/api/v2/devices", headers=auth, json={"installation_id": str(uuid4()),
        "label": "postgres-drill", "app_version": "test"})
    assert response.status_code == 200
    device = response.json()["device_id"]
    response = await http.post("/api/v2/assist-sessions", headers={**auth, "Idempotency-Key": str(uuid4())},
        json={"device_id": device, "protocol_version": "2.0"})
    assert response.status_code == 201
    session = response.json()["session_id"]
    async with connect(base.replace("https://", "wss://")+f"/api/v2/assist-sessions/{session}/stream",
                       ssl=context, additional_headers=auth, proxy=None) as ws:
        ready = json.loads(await asyncio.wait_for(ws.recv(), 10)); ServerMessage.model_validate(ready)
        assert ready["type"] == "session.ready" and ready["capabilities"]["backend"] == "fake"
        await ws.send(json.dumps({"type": "session.stop", "protocol_version": "2.0", "session_id": session,
            "connection_id": ready["connection_id"], "seq": 1, "reason": "user_stop"}))
        stopped = json.loads(await asyncio.wait_for(ws.recv(), 10)); ServerMessage.model_validate(stopped)
        assert stopped["type"] == "session.stopped"
    summary = (await http.get(f"/api/v2/assist-sessions/{session}", headers=auth)).json()
    assert summary["state"] == "ended" and summary["end_reason"] == "user_stop"
    return session


async def exercise_api(cluster, application, directory, emit):
    import httpx
    import uvicorn
    from run_fake_demo import demo_environment
    from eyeguide.adapters.identity_store import IdentityDatabase
    database = IdentityDatabase(application)
    try:
        with demo_environment(directory, test_database=database) as (app, ca, cert, key):
            listener = socket.socket(); listener.bind(("127.0.0.1", 0))
            base = "https://localhost:"+str(listener.getsockname()[1])
            server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False,
                ssl_certfile=str(cert), ssl_keyfile=str(key), ws="websockets-sansio"))
            thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True); thread.start()
            try:
                deadline = time.monotonic()+15
                while not server.started:
                    assert thread.is_alive() and time.monotonic() < deadline
                    await asyncio.sleep(.02)
                auth = {"Authorization": "Bearer "+(directory/"demo-a.token").read_text(encoding="utf-8").strip()}
                context = ssl.create_default_context(cafile=str(ca))
                async with httpx.AsyncClient(base_url=base, verify=context, trust_env=False, timeout=10) as http:
                    await api_check(http, context, base, auth)
                    emit({"event": "signed_https_session", "database": "postgresql", "perception": "fake", "verified": True})
                    await asyncio.to_thread(cluster.stop)
                    unavailable = await http.get("/api/v2/me", headers=auth)
                    readiness = await http.get("/readyz")
                    assert unavailable.status_code == readiness.status_code == 503
                    assert unavailable.json()["error"]["retryable"] is True
                    assert readiness.json()["reason"] == "storage_unavailable"
                    emit({"event": "database_outage", "http_status": 503, "reason": "storage_unavailable"})
                    await asyncio.to_thread(cluster.start)
                    assert (await http.get("/readyz")).status_code == 200
                    await api_check(http, context, base, auth)
                    emit({"event": "database_recovered", "same_api_process": True, "new_session_verified": True})
            finally:
                server.should_exit = True
                await asyncio.to_thread(thread.join, 15); listener.close()
                assert not thread.is_alive(), "API shutdown incomplete"
    finally:
        database.close()


def run(args, directory, emit):
    from alembic import command
    from alembic.config import Config
    from eyeguide.adapters.identity_store import IdentityDatabase
    from eyeguide.operations.backup import pg_connect, backup_database, inspect_backup, restore_database, database_summary
    from psycopg import sql
    from psycopg.errors import InsufficientPrivilege
    cluster = Cluster(directory, args.pg_bin.resolve())
    try:
        cluster.start()
        migrator, app_role, restore_role = ("eg_"+name+"_"+uuid4().hex[:8] for name in ("migrate", "app", "restore"))
        migration_password, app_password, restore_password = (secrets.token_urlsafe(32) for _ in range(3))
        source = "eyeguide_source_"+uuid4().hex[:10]
        restored_name = "eyeguide_restore_"+uuid4().hex[:10]
        with pg_connect(cluster.url(cluster.bootstrap, cluster.password, "postgres")) as admin:
            for role, password, createdb in ((migrator, migration_password, False), (app_role, app_password, False),
                                             (restore_role, restore_password, True)):
                admin.execute(sql.SQL("CREATE ROLE {} LOGIN NOSUPERUSER NOCREATEROLE NOREPLICATION {} PASSWORD {}").format(
                    sql.Identifier(role), sql.SQL("CREATEDB" if createdb else "NOCREATEDB"), sql.Literal(password)))
            admin.execute(sql.SQL("CREATE DATABASE {} OWNER {} TEMPLATE template0").format(sql.Identifier(source), sql.Identifier(migrator)))
        migration_url = cluster.url(migrator, migration_password, source)
        application = cluster.url(app_role, app_password, source)
        restore_admin = cluster.url(restore_role, restore_password, "postgres")
        database = IdentityDatabase(migration_url)
        try:
            config = Config(str(PROJECT/"alembic.ini"))
            with database.engine.begin() as connection:
                config.attributes["connection"] = connection; command.upgrade(config, "head")
            database.assert_schema()
        finally: database.close()
        with pg_connect(migration_url) as connection:
            grant_app(connection, source, app_role)
            version = connection.execute("SHOW server_version").fetchone()[0]
        assert check_app_privileges(application)
        emit({"event": "migrated", "server_version": version, "app_no_ddl_or_admin": True, "tls": "verify-full"})
        if args.scenario == "all":
            asyncio.run(exercise_api(cluster, application, directory/"api", emit))
            # 只运行已有的一项真实PG专项，且明确指向本次创建的库；没有未知/生产目标。
            environment = {**os.environ, "EYEGUIDE_TEST_POSTGRES_URL": migration_url, "PYTHONPATH": str(PROJECT/"src")}
            test = subprocess.run([sys.executable, "-B", "-m", "unittest", "discover", "-s", str(PROJECT/"tests"),
                "-p", "test_identity_postgres.py", "-v"], env=environment, capture_output=True, timeout=45)
            assert test.returncode == 0, "existing PostgreSQL lifecycle check failed"
            emit({"event": "existing_postgres_check", "passed": True})
        else:
            # 定向恢复复查不重跑已通过API/停库场景；经应用最小权限账号写入非零合成记录。
            from eyeguide.application.identity_service import IdentityService
            from eyeguide.application.runtime_instance import RuntimeInstanceService, InstanceLeasePolicy
            from eyeguide.domain.identity import VerifiedIdentity
            seed = IdentityDatabase(application)
            try:
                identity = VerifiedIdentity("https://synthetic.example.invalid", "postgres-synthetic")
                device = IdentityService(seed).register_device(identity, uuid4(), "synthetic", "test")
                instance = RuntimeInstanceService(seed, InstanceLeasePolicy()); instance.start()
                with seed.transaction() as repository:
                    user = repository.get_or_create_user(identity)
                    record = repository.create_session_idempotently(user.user_id, device.device_id, uuid4(), "c"*64)
                    repository.mark_assist_session_active(user.user_id, record.id, instance_id=instance.instance_id)
                    repository.save_settings(user.user_id, 0, True, 1.25, "detailed")
                    repository.finish_assist_session(user.user_id, record.id, "ended", "user_stop", 3, 2, 1,
                        instance_id=instance.instance_id)
                instance.close()
            finally: seed.close()
            emit({"event": "synthetic_seed", "database": "real_postgresql", "used_application_role": True})
        backup = directory/"backup"
        manifest = backup_database(migration_url, backup, args.pg_bin)
        assert inspect_backup(backup, pg_bin=args.pg_bin) == manifest
        restored = restore_database(backup, admin_url=restore_admin, new_database=restored_name, pg_bin=args.pg_bin)
        assert restored["verified"] and not restored["switched"]
        restored_app = cluster.url(app_role, app_password, restored_name)
        try:
            with pg_connect(restored_app) as connection: connection.execute("SELECT id FROM users LIMIT 1")
        except InsufficientPrivilege:
            pass
        else: raise AssertionError("restore unexpectedly inherited application privileges")
        with pg_connect(cluster.url(restore_role, restore_password, restored_name)) as connection:
            grant_app(connection, restored_name, app_role)
        assert check_app_privileges(restored_app)
        with pg_connect(restored_app) as connection:
            summary = database_summary(connection, "postgresql")
        assert summary == manifest["summary"]
        emit({"event": "backup_restore", "verified": True, "switched": False, "summary": summary,
            "restore_requires_explicit_app_grant": True, "restored_app_no_ddl_or_admin": True})
    finally:
        cluster.stop()
        emit({"event": "shutdown", "postgres_stopped": not cluster.running, "system_service_installed": False})
    emit({"event": "passed", "scenario": args.scenario,
        "scope": "isolated real PostgreSQL, TLS, synthetic data; all includes signed test identity/Fake perception; not production IdP/Android/field"})


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"): stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pg-bin", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--scenario", choices=("all", "backup"), default="all", help="backup定向复查，不重复API/停库步骤")
    args = parser.parse_args()
    directory = (args.output_dir or PROJECT/".local/postgres-verification"/uuid4().hex[:10]).resolve()
    if not directory.is_relative_to((PROJECT/".local").resolve()) or directory.exists():
        parser.error("只能使用v2/.local下的新私有目录")
    private_directory(directory)
    with (directory/"report.jsonl").open("x", encoding="utf-8") as report:
        def emit(value):
            line = json.dumps(value, ensure_ascii=False, allow_nan=False)
            print(line, flush=True); report.write(line+"\n"); report.flush()
        try: run(args, directory, emit)
        except Exception as error:
            from eyeguide.operations.backup import OperationError
            emit({"event": "failed", "error_type": type(error).__name__,
                  "code": error.code if isinstance(error, OperationError) else "POSTGRES_CHECK_FAILED"})
            raise SystemExit(1)
