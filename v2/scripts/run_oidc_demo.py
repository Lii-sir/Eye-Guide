"""可持续运行的本机真实IdP+HTTPS Fake后端，供SDK具备后的浏览器/手机联调。"""

import argparse
import asyncio
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
from uuid import uuid4

from verify_oidc import PROJECT, Keycloak, realm, port
from verify_postgres import private_directory


async def serve(args, directory):
    import uvicorn
    from alembic import command
    from alembic.config import Config
    from run_fake_demo import prepare_tls, DemoVision
    from eyeguide.adapters.access_tokens import JwtAccessTokenVerifier
    from eyeguide.adapters.identity_store import IdentityDatabase
    from eyeguide.adapters.fake import SystemClock
    from eyeguide.entrypoints.api.v2_app import create_app
    from eyeguide.runtime.session_manager import SessionManager
    username, password = "synthetic-"+uuid4().hex[:8], secrets.token_urlsafe(32)
    credentials = directory/"synthetic-user.json"
    credentials.write_text(json.dumps({"username": username, "password": password}), encoding="utf-8")
    realm_file = directory/"realm.json"
    value = realm(f"https://localhost:{port()}/callback", f"https://localhost:{port()}/logout", username, password)
    value["accessTokenLifespan"] = 120
    realm_file.write_text(json.dumps(value), encoding="utf-8")
    idp = None; database = None; server = None; serving = None; listener = None
    try:
        idp = Keycloak(directory, args, realm_file)
        discovery = await idp.start()
        bindings = None
        if os.name == "nt":
            result = subprocess.run(["powershell", "-NoProfile", "-Command",
                f"Get-NetTCPConnection -OwningProcess {int(idp.process.pid)} -State Listen -ErrorAction Stop | Select-Object -ExpandProperty LocalAddress | ConvertTo-Json -Compress"],
                capture_output=True, text=True, timeout=15, creationflags=subprocess.CREATE_NO_WINDOW)
            if result.returncode == 0:
                bindings = json.loads(result.stdout)
                if isinstance(bindings, str): bindings = [bindings]
                assert bindings and all(address in ("127.0.0.1", "::1") for address in bindings)
        backend = directory/"backend"; backend.mkdir()
        ca, cert, key = prepare_tls(backend)
        database = IdentityDatabase("sqlite+pysqlite:///"+(backend/"identity.sqlite3").as_posix())
        config = Config(str(PROJECT/"alembic.ini"))
        with database.engine.begin() as connection:
            config.attributes["connection"] = connection; command.upgrade(config, "head")
        verifier = JwtAccessTokenVerifier(idp.issuer, "eyeguide-api", discovery["jwks_uri"], ca_file=str(idp.ca))
        app = create_app(database, verifier, SessionManager(DemoVision, SystemClock()))
        listener = socket.socket(); listener.bind(("127.0.0.1", 0))
        base = "https://localhost:"+str(listener.getsockname()[1])
        server = uvicorn.Server(uvicorn.Config(app, access_log=False, log_level="warning", ws="websockets-sansio",
            ssl_certfile=str(cert), ssl_keyfile=str(key)))
        serving = asyncio.create_task(server.serve(sockets=[listener]))
        deadline = asyncio.get_running_loop().time()+15
        while not server.started:
            assert not serving.done() and asyncio.get_running_loop().time() < deadline
            await asyncio.sleep(.02)
        print(json.dumps({"event": "ready", "issuer": idp.issuer, "api_base": base,
            "idp_ca": str(idp.ca), "api_ca": str(ca), "private_synthetic_credentials_file": str(credentials),
            "idp_listener_addresses": bindings, "identity": "real_keycloak", "perception": "explicit_fake"}), flush=True)
        if args.run_seconds:
            await asyncio.sleep(args.run_seconds); server.should_exit = True
        await serving
    finally:
        if server: server.should_exit = True
        if serving and not serving.done(): await asyncio.wait_for(serving, 15)
        if listener: listener.close()
        if database: database.close()
        if idp: idp.close()
        credentials.unlink(missing_ok=True); realm_file.unlink(missing_ok=True)
        print(json.dumps({"event": "shutdown", "idp_exited": idp is None or idp.process is None or idp.process.poll() is not None,
            "synthetic_password_file_removed": not credentials.exists()}), flush=True)


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"): stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--keycloak", type=Path, required=True)
    parser.add_argument("--java", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--run-seconds", type=int, help="仅用于短启动/退出检查，默认Ctrl+C结束")
    args = parser.parse_args()
    if args.run_seconds is not None and not 1 <= args.run_seconds <= 3600: parser.error("run-seconds需1..3600")
    directory = (args.output_dir or PROJECT/".local/oidc-demo"/uuid4().hex[:10]).resolve()
    if directory.exists() or not directory.is_relative_to((PROJECT/".local").resolve()): parser.error("只用项目内新目录")
    private_directory(directory)
    try: asyncio.run(serve(args, directory))
    except KeyboardInterrupt: pass
    except Exception as error:
        print(json.dumps({"event": "failed", "error_type": type(error).__name__})); raise SystemExit(1)
