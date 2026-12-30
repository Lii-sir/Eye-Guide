"""真实隔离Keycloak的Code+PKCE/HTTPS/JWKS联调；合成用户口令仅在本验证器与IdP之间使用。"""

import argparse
import asyncio
import base64
import hashlib
from html.parser import HTMLParser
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
from urllib.parse import parse_qs, urlsplit, urljoin
from uuid import uuid4

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT/"src"))
sys.dont_write_bytecode = True
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"


def port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0)); return listener.getsockname()[1]


class Form(HTMLParser):
    def __init__(self, text):
        super().__init__(); self.action = None; self.fields = {}; self.feed(text)
    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == "form" and self.action is None: self.action = values.get("action")
        if tag == "input" and values.get("name") and values.get("type") != "password":
            self.fields[values["name"]] = values.get("value", "")


def realm(client_redirect, logout_redirect, username, password):
    def client(name, audience):
        return {"clientId": name, "protocol": "openid-connect", "enabled": True, "publicClient": True,
            "standardFlowEnabled": True, "directAccessGrantsEnabled": False, "implicitFlowEnabled": False,
            "serviceAccountsEnabled": False, "fullScopeAllowed": False, "redirectUris": [client_redirect, "com.eyeguide.android:/oauth2redirect"],
            "attributes": {"pkce.code.challenge.method": "S256", "access.token.header.type.rfc9068": "true",
                "access.token.signed.response.alg": "RS256",
                "post.logout.redirect.uris": logout_redirect+"##com.eyeguide.android:/logout"},
            "protocolMappers": [
                {"name": "api-audience", "protocol": "openid-connect", "protocolMapper": "oidc-audience-mapper",
                 "config": {"included.client.audience": audience, "access.token.claim": "true", "id.token.claim": "false"}},
                {"name": "rfc-client-id", "protocol": "openid-connect", "protocolMapper": "oidc-hardcoded-claim-mapper",
                 "config": {"claim.name": "client_id", "claim.value": name, "jsonType.label": "String",
                            "access.token.claim": "true", "id.token.claim": "false", "userinfo.token.claim": "false"}}]}
    return {"realm": "eyeguide-test", "enabled": True, "sslRequired": "all", "registrationAllowed": False,
        "resetPasswordAllowed": False, "eventsEnabled": False, "eventsListeners": [], "accessTokenLifespan": 20,
        "revokeRefreshToken": True, "refreshTokenMaxReuse": 0, "ssoSessionIdleTimeout": 300,
        "clients": [{"clientId": name, "protocol": "openid-connect", "bearerOnly": True, "enabled": True}
                    for name in ("eyeguide-api", "other-api")]+[client("eyeguide-android", "eyeguide-api"), client("eyeguide-wrong", "other-api")],
        "users": [{"username": username, "enabled": True, "emailVerified": True, "firstName": "Synthetic",
            "lastName": "User", "email": "synthetic@example.invalid", "requiredActions": [],
            "credentials": [{"type": "password", "value": password, "temporary": False}]}]}


class Keycloak:
    def __init__(self, root, args, realm_file, *, database_settings=None):
        self.configure(root, args, database_settings=database_settings)
        self.execute(["import", "--file", str(realm_file)])

    @classmethod
    def reopen(cls, root, args, issuer, *, database_settings):
        """恢复本机既有realm；保留CA/端口/数据库，不重新导入或新建用户。"""
        address = urlsplit(issuer)
        if address.scheme != "https" or address.hostname != "localhost" or not address.port:
            raise ValueError("existing local issuer required")
        instance = cls.__new__(cls)
        instance.configure(root, args, database_settings=database_settings, https_port=address.port)
        if instance.issuer != issuer:
            instance.close()
            raise ValueError("issuer mismatch")
        return instance

    def configure(self, root, args, *, database_settings=None, https_port=None):
        self.root = root
        self.port = https_port or port(); self.base = "https://localhost:"+str(self.port)
        self.issuer = self.base+"/realms/eyeguide-test"
        from run_fake_demo import prepare_tls
        self.ca, cert, key = prepare_tls(root)
        home, java = args.keycloak.resolve(), args.java.resolve()
        self.command = [str(java), "-Xms64m", "-Xmx768m",
            "--add-opens=java.base/java.util=ALL-UNNAMED", "--add-opens=java.base/java.util.concurrent=ALL-UNNAMED",
            "--add-opens=java.base/java.security=ALL-UNNAMED", "--add-opens=java.base/java.lang=ALL-UNNAMED",
            "--enable-native-access=ALL-UNNAMED", "-Duser.language=en", "-Duser.country=US",
            "-Djava.util.concurrent.ForkJoinPool.common.threadFactory=io.quarkus.bootstrap.forkjoin.QuarkusForkJoinWorkerThreadFactory",
            "-Dkc.home.dir="+str(home), "-Djboss.server.config.dir="+str(home/"conf"),
            "-Dkeycloak.theme.dir="+str(home/"themes"), "-cp", str(home/"lib/quarkus-run.jar"),
            "io.quarkus.bootstrap.runner.QuarkusEntryPoint"]
        (root/"database").mkdir(exist_ok=True)
        self.environment = {k: v for k, v in os.environ.items() if not k.startswith(("KC_", "JAVA_", "JDK_", "_JAVA"))}
        self.environment.update(KC_DB="dev-file", KC_DB_URL="jdbc:h2:file:"+(root/"database/identity").as_posix()+";DB_CLOSE_ON_EXIT=FALSE;NON_KEYWORDS=VALUE",
            KC_DB_USERNAME="eg_identity", KC_DB_PASSWORD=secrets.token_urlsafe(32), KC_CACHE="local",
            KC_HTTP_ENABLED="false", KC_HTTP_HOST="127.0.0.1", KC_HTTPS_PORT=str(self.port),
            KC_HOSTNAME=self.base, KC_HTTPS_CERTIFICATE_FILE=str(cert), KC_HTTPS_CERTIFICATE_KEY_FILE=str(key),
            KC_LOG_LEVEL="warn", KC_HEALTH_ENABLED="false", KC_METRICS_ENABLED="false")
        if database_settings is not None:
            # 候选组合入口可复用真实独立PG库；原单项验证默认dev-file行为不变。
            self.environment.update(database_settings)
        self.process = None
        self.log = (root/"keycloak.log").open("ab")

    def execute(self, arguments):
        for attempt in range(2):
            command = list(self.command)
            if attempt: command.insert(1, "-Dkc.config.built=true")
            result = subprocess.run([*command, *arguments], env=self.environment, stdout=self.log, stderr=subprocess.STDOUT,
                timeout=120, creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
            if result.returncode == 0: return
            if result.returncode != 10: break
        raise RuntimeError("Keycloak import failed; see private local log")

    async def start(self):
        import httpx
        for attempt in range(2):
            command = list(self.command)
            if attempt: command.insert(1, "-Dkc.config.built=true")
            self.process = subprocess.Popen([*command, "start-dev"], env=self.environment, stdout=self.log, stderr=subprocess.STDOUT,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
            deadline = time.monotonic()+120
            async with httpx.AsyncClient(verify=ssl.create_default_context(cafile=str(self.ca)), trust_env=False, timeout=2) as client:
                while time.monotonic() < deadline:
                    if self.process.poll() is not None: break
                    try:
                        response = await client.get(self.issuer+"/.well-known/openid-configuration")
                        if response.status_code == 200:
                            result = response.json()
                            assert result["issuer"] == self.issuer
                            assert all(urlsplit(result[k]).scheme == "https" for k in ("authorization_endpoint", "token_endpoint", "jwks_uri"))
                            return result
                    except httpx.TransportError: pass
                    await asyncio.sleep(.2)
            if self.process.poll() != 10: break
        raise RuntimeError("Keycloak HTTPS startup unavailable")

    def close(self):
        if self.process and self.process.poll() is None:
            self.process.terminate()
            try: self.process.wait(15)
            except subprocess.TimeoutExpired: self.process.kill(); self.process.wait(5)
        self.log.close()


async def authorize(agent, discovery, client_id, redirect, username, password, prompt=None):
    verifier = secrets.token_urlsafe(48); state = secrets.token_urlsafe(32)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    values = {"response_type": "code", "client_id": client_id, "redirect_uri": redirect,
        "scope": "openid", "state": state, "code_challenge": challenge, "code_challenge_method": "S256"}
    if prompt: values["prompt"] = prompt
    response = await agent.get(discovery["authorization_endpoint"], params=values)
    if response.status_code == 200:
        form = Form(response.text)
        assert form.action and urlsplit(form.action).netloc == urlsplit(discovery["issuer"]).netloc
        response = await agent.post(form.action, data={**form.fields, "username": username, "password": password})
    assert response.is_redirect, "authorization did not redirect (see private IdP state)"
    callback = response.headers["location"]
    assert callback.split("?")[0] == redirect
    values = parse_qs(urlsplit(callback).query)
    assert values.get("state") == [state]
    assert not values.get("iss") or values["iss"] == [discovery["issuer"]]
    if prompt == "none": return values
    assert "code" in values and "error" not in values
    response = await agent.post(discovery["token_endpoint"], data={"grant_type": "authorization_code", "client_id": client_id,
        "code": values["code"][0], "redirect_uri": redirect, "code_verifier": verifier})
    assert response.status_code == 200
    return response.json()


async def exercise(args, directory, emit):
    import httpx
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
    redirect = f"https://localhost:{port()}/callback"; logout_redirect = redirect.replace("/callback", "/logout")
    realm_file = directory/"realm.json"
    realm_file.write_text(json.dumps(realm(redirect, logout_redirect, username, password)), encoding="utf-8")
    idp = Keycloak(directory, args, realm_file)
    database = None; server = None; thread = None; listener = None
    try:
        discovery = await idp.start()
        emit({"event": "real_idp_ready", "version": "26.8.4", "https": True, "external_bind": False})
        async with httpx.AsyncClient(verify=ssl.create_default_context(cafile=str(idp.ca)), trust_env=False, timeout=15,
                                    follow_redirects=False) as agent:
            tokens = await authorize(agent, discovery, "eyeguide-android", redirect, username, password)
            verifier = JwtAccessTokenVerifier(idp.issuer, "eyeguide-api", discovery["jwks_uri"], ca_file=str(idp.ca))
            try:
                identity = verifier.verify(tokens["access_token"])
            except Exception as error:
                import jwt
                header = jwt.get_unverified_header(tokens["access_token"])
                emit({"event": "token_contract_failure", "header_type": header.get("typ"), "algorithm": header.get("alg"),
                    "cause_type": type(error.__cause__).__name__, "missing_claim": getattr(error.__cause__, "claim", None)})
                raise
            emit({"event": "authorization_code_pkce", "actual_idp_token": True, "rfc9068_verified": True})
            database = IdentityDatabase("sqlite+pysqlite:///"+(directory/"backend.sqlite3").as_posix())
            config = Config(str(PROJECT/"alembic.ini"))
            with database.engine.begin() as connection:
                config.attributes["connection"] = connection; command.upgrade(config, "head")
            app = create_app(database, verifier, SessionManager(DemoVision, SystemClock()))
            backend = directory/"backend"; backend.mkdir()
            ca, cert, key = prepare_tls(backend)
            listener = socket.socket(); listener.bind(("127.0.0.1", 0)); base = "https://localhost:"+str(listener.getsockname()[1])
            server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False, ws="websockets-sansio",
                ssl_certfile=str(cert), ssl_keyfile=str(key)))
            thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True); thread.start()
            deadline = time.monotonic()+15
            while not server.started:
                assert thread.is_alive() and time.monotonic() < deadline; await asyncio.sleep(.02)
            async with httpx.AsyncClient(base_url=base, verify=ssl.create_default_context(cafile=str(ca)), trust_env=False, timeout=10) as api:
                from verify_postgres import api_check
                auth = {"Authorization": "Bearer "+tokens["access_token"]}
                await api_check(api, ssl.create_default_context(cafile=str(ca)), base, auth)
                emit({"event": "backend_session", "identity": "real_keycloak", "perception": "explicit_fake", "started_stopped": True})
                wrong = await authorize(agent, discovery, "eyeguide-wrong", redirect, username, password)
                assert (await api.get("/api/v2/me", headers={"Authorization": "Bearer "+wrong["access_token"]})).status_code == 401
                assert (await api.get("/api/v2/me", headers={"Authorization": "Bearer "+tokens["id_token"]})).status_code == 401
                emit({"event": "audience_and_token_type_rejected", "verified": True})
                refresh_started = time.time()
                response = await agent.post(discovery["token_endpoint"], data={"grant_type": "refresh_token",
                    "client_id": "eyeguide-android", "refresh_token": tokens["refresh_token"]})
                assert response.status_code == 200
                fresh = response.json()
                assert fresh["refresh_token"] != tokens["refresh_token"]
                assert verifier.verify(fresh["access_token"]).subject == identity.subject
                assert (await api.get("/api/v2/me", headers={"Authorization": "Bearer "+fresh["access_token"]})).status_code == 200
                emit({"event": "refresh_verified", "rotated": True})
                response = await agent.post(discovery["revocation_endpoint"], data={"client_id": "eyeguide-android",
                    "token": fresh["refresh_token"], "token_type_hint": "refresh_token"})
                assert response.status_code == 200
                emit({"event": "revoke_accepted", "http_status": response.status_code})
                response = await agent.post(discovery["token_endpoint"], data={"grant_type": "refresh_token",
                    "client_id": "eyeguide-android", "refresh_token": fresh["refresh_token"]})
                assert response.status_code == 400
                emit({"event": "revoked_refresh_rejected", "http_status": response.status_code})
                # 退出不伪报stateless access JWT立即失效，明确记录其剩余有效期边界。
                assert (await api.get("/api/v2/me", headers={"Authorization": "Bearer "+fresh["access_token"]})).status_code == 200
                state = secrets.token_urlsafe(32)
                response = await agent.get(discovery["end_session_endpoint"], params={"client_id": "eyeguide-android",
                    "post_logout_redirect_uri": logout_redirect, "state": state})
                if response.status_code == 200:
                    form = Form(response.text)
                    action = urljoin(str(response.url), form.action or "")
                    emit({"event": "browser_logout_confirmation", "http_status": response.status_code, "form_present": bool(form.action),
                        "same_origin": urlsplit(action).netloc == urlsplit(idp.base).netloc})
                    assert form.action and urlsplit(action).netloc == urlsplit(idp.base).netloc and urlsplit(action).scheme == "https"
                    response = await agent.post(action, data={**form.fields, "confirmLogout": "yes"})
                assert response.is_redirect and response.headers["location"].split("?")[0] == logout_redirect
                assert parse_qs(urlsplit(response.headers["location"]).query).get("state") == [state]
                result = await authorize(agent, discovery, "eyeguide-android", redirect, username, password, prompt="none")
                assert result.get("error") == ["login_required"]
                emit({"event": "negative_refresh_logout", "wrong_audience_rejected": True, "id_token_rejected": True,
                    "refresh_rotated": True, "revoked_refresh_rejected": True, "browser_sso_cleared": True,
                    "access_remains_until_expiry": True})
                await asyncio.sleep(max(0, refresh_started+fresh["expires_in"]+2-time.time()))
                response = await api.get("/api/v2/me", headers={"Authorization": "Bearer "+fresh["access_token"]})
                assert response.status_code == 401 and response.json()["error"]["code"] == "AUTH_EXPIRED"
                emit({"event": "real_expiry_rejected", "short_test_lifetime_seconds": fresh["expires_in"]})
    finally:
        if server: server.should_exit = True
        if thread:
            await asyncio.to_thread(thread.join, 15); assert not thread.is_alive()
        if listener: listener.close()
        if database: database.close()
        idp.close()
        realm_file.unlink(missing_ok=True)
        emit({"event": "shutdown", "idp_exited": idp.process is None or idp.process.poll() is not None})
    emit({"event": "passed", "scope": "real local Keycloak, synthetic browser HTTP form+PKCE, verified TLS/JWKS, backend session; not Android/production"})


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"): stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--keycloak", type=Path, required=True)
    parser.add_argument("--java", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path)
    args = parser.parse_args()
    directory = (args.output_dir or PROJECT/".local/oidc-verification"/uuid4().hex[:10]).resolve()
    if not directory.is_relative_to((PROJECT/".local").resolve()) or directory.exists(): parser.error("只用项目内新目录")
    from verify_postgres import private_directory
    private_directory(directory)
    with (directory/"report.jsonl").open("x", encoding="utf-8") as report:
        def emit(value):
            line = json.dumps(value, ensure_ascii=False)
            print(line, flush=True); report.write(line+"\n"); report.flush()
        try: asyncio.run(exercise(args, directory, emit))
        except Exception as error:
            emit({"event": "failed", "error_type": type(error).__name__})
            raise SystemExit(1)
