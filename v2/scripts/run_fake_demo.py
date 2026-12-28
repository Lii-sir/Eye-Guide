"""本机 HTTPS + 签名令牌 + SQLite 的 Android 联调入口；不替代生产配置。"""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import ip_address
from pathlib import Path
import argparse
import json
import sys
import threading
from uuid import uuid4

from alembic import command
from alembic.config import Config
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
import jwt
import uvicorn

from eyeguide.adapters.access_tokens import JwtAccessTokenVerifier
from eyeguide.adapters.fake import SystemClock
from eyeguide.adapters.identity_store import IdentityDatabase
from eyeguide.domain.session import SpeechCandidate, VisionResult
from eyeguide.entrypoints.api.v2_app import create_app
from eyeguide.runtime.connection_lease import ConnectionPolicy
from eyeguide.runtime.session_manager import SessionManager
from eyeguide.runtime.inference_worker import ProcessVisionWorker, WorkerPolicy


PROJECT = Path(__file__).resolve().parents[1]
ISSUER = "https://eyeguide.local.invalid"
AUDIENCE = "eyeguide-api"


class DemoVision:
    def analyze(self, image_bytes: bytes) -> VisionResult:
        # 明确播报为模拟数据，便于检查 TTL、静音和停止，不提供真实避障判断。
        return VisionResult(
            hazard_level="medium", hazard_summary="Fake 模拟提醒",
            capabilities={"obstacles": False, "depth": False, "blind_road": False},
            model_versions={"backend": "fake"},
            speech=SpeechCandidate("FAKE_DEMO", "这是联调语音，模拟前方提醒", "normal", "fake-demo"),
        )


def prepare_tls(directory: Path) -> tuple[Path, Path, Path]:
    ca_path, cert_path, key_path = (directory / name for name in ("ca.crt", "server.crt", "server.key"))
    if all(path.exists() for path in (ca_path, cert_path, key_path)):
        cert = x509.load_pem_x509_certificate(cert_path.read_bytes())
        if cert.not_valid_after_utc <= datetime.now(timezone.utc):
            raise ValueError("联调证书已过期，请使用新的 --state-dir 并重新手动信任新 CA")
        return ca_path, cert_path, key_path
    if any(path.exists() for path in (ca_path, cert_path, key_path)):
        raise ValueError("联调证书文件不完整，请选择新的 --state-dir，不覆盖现有证书")
    now = datetime.now(timezone.utc)
    ca_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "EyeGuide local demo CA")])
    ca = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(ca_key.public_key())
          .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(minutes=5))
          .not_valid_after(now + timedelta(days=7))
          .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
          .add_extension(x509.KeyUsage(digital_signature=True, content_commitment=False, key_encipherment=False,
                                      data_encipherment=False, key_agreement=False, key_cert_sign=True,
                                      crl_sign=True, encipher_only=False, decipher_only=False), critical=True)
          .sign(ca_key, hashes.SHA256()))
    server_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    server_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    cert = (x509.CertificateBuilder().subject_name(server_name).issuer_name(name)
            .public_key(server_key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=5)).not_valid_after(now + timedelta(days=7))
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .add_extension(x509.SubjectAlternativeName([
                x509.DNSName("localhost"), x509.IPAddress(ip_address("127.0.0.1")),
                x509.IPAddress(ip_address("10.0.2.2")),
            ]), critical=False).sign(ca_key, hashes.SHA256()))
    ca_path.write_bytes(ca.public_bytes(serialization.Encoding.PEM))
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(server_key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                 serialization.NoEncryption()))
    return ca_path, cert_path, key_path


@contextmanager
def demo_environment(directory: Path, *, process_worker: bool = False, vision_config=None, session_limits=None, test_identity_minutes=20,
                     navigation_service=None, test_database=None):
    if not 1 <= test_identity_minutes <= 180:
        raise ValueError("本机测试身份期限需在1—180分钟内；不影响生产身份配置")
    directory.mkdir(parents=True, exist_ok=True)
    ca_path, cert_path, key_path = prepare_tls(directory)
    signing_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    kid = uuid4().hex
    public = jwt.algorithms.RSAAlgorithm.to_jwk(signing_key.public_key(), as_dict=True)
    public.update(kid=kid, use="sig", alg="RS256")
    payload = json.dumps({"keys": [public]}).encode()

    class JwksHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path != "/jwks":
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, format, *args):
            pass

    # 只向本机验证器公开临时公钥，JWT 仍经过正式签名/发行者/受众/时间检查。
    jwks = ThreadingHTTPServer(("127.0.0.1", 0), JwksHandler)
    thread = threading.Thread(target=jwks.serve_forever, daemon=True, name="demo-jwks")
    thread.start()
    owns_database = test_database is None
    database = test_database or IdentityDatabase("sqlite+pysqlite:///" + (directory / "demo.sqlite3").as_posix())
    try:
        config = Config(str(PROJECT / "alembic.ini"))
        if owns_database:
            with database.engine.begin() as connection:
                config.attributes["connection"] = connection
                command.upgrade(config, "head")
        else:
            # 仅测试调用者显式注入的独立库；迁移由调用者先做，不提升Web服务账号权限。
            database.assert_schema()
        now = datetime.now(timezone.utc)
        for subject in ("demo-a", "demo-b"):
            token = jwt.encode({"iss": ISSUER, "aud": AUDIENCE, "sub": subject, "iat": now,
                                "exp": now + timedelta(minutes=test_identity_minutes), "client_id": "eyeguide-demo-android",
                                "jti": uuid4().hex}, signing_key, algorithm="RS256",
                               headers={"typ": "at+jwt", "kid": kid})
            (directory / (subject + ".token")).write_text(token, encoding="utf-8")
        verifier = JwtAccessTokenVerifier(ISSUER, AUDIENCE, f"http://127.0.0.1:{jwks.server_port}/jwks")
        if vision_config is not None:
            app = create_app(database, verifier, vision_config=vision_config, session_limits=session_limits,
                             diagnostics_path=directory / "runtime-diagnostics.json", navigation_service=navigation_service)
        elif process_worker:
            worker = ProcessVisionWorker(DemoVision, WorkerPolicy.from_environment(
                max_sessions=2, max_frame_bytes=1_500_000), backend="fake")
            manager = SessionManager(None, SystemClock(), inference_worker=worker)
        else:
            manager = SessionManager(DemoVision, SystemClock())
        if vision_config is None:
            app = create_app(database, verifier, manager, diagnostics_path=directory / "runtime-diagnostics.json",
                             navigation_service=navigation_service)
        yield app, ca_path, cert_path, key_path
    finally:
        if owns_database:
            database.close()
        jwks.shutdown()
        thread.join(timeout=2)
        jwks.server_close()


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(
        description="仅限本机的已鉴权 HTTPS Fake 联调服务",
        epilog="从 v2 执行 uv run python scripts/run_fake_demo.py。Android 仅用 debug APK，"
               "手动安装输出的 ca.crt 为用户 CA，并把 demo-a.token 或 demo-b.token 填入访问令牌。"
               "模拟器地址 https://10.0.2.2:8443；USB 真机先执行 adb reverse tcp:8443 tcp:8443，"
               "再用 https://localhost:8443。服务不监听局域网；不适用于公网或 release。",
    )
    parser.add_argument("--port", type=int, default=8443)
    parser.add_argument("--state-dir", type=Path, default=PROJECT / ".local" / "fake-demo")
    parser.add_argument("--process-worker", action="store_true", help="使用受控独立进程执行 Fake，保留同样的模拟语音")
    parser.add_argument("--navigation-demo", action="store_true", help="显式启用演示选点/步行路线，不调用真实高德")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("端口必须在 1—65535 范围内")
    directory = args.state_dir.resolve()
    navigation = None
    if args.navigation_demo:
        from eyeguide.adapters.amap_walking import DemoWalking
        from eyeguide.application.navigation_service import NavigationService
        navigation = NavigationService(DemoWalking(), SystemClock())
    with demo_environment(directory, process_worker=args.process_worker, navigation_service=navigation) as (app, ca, cert, key):
        print(f"HTTPS Fake: https://localhost:{args.port}（仅监听 127.0.0.1）", flush=True)
        print(f"联调 CA: {ca}；两用户测试令牌: {directory / 'demo-a.token'}、{directory / 'demo-b.token'}", flush=True)
        print("令牌有效期 20 分钟；不输出令牌内容，不注册真实账户，不将此入口用于公网部署。", flush=True)
        uvicorn.run(app, host="127.0.0.1", port=args.port, workers=1, access_log=False,
                    ws="websockets-sansio", ws_max_size=ConnectionPolicy().max_message_bytes,
                    ssl_certfile=str(cert), ssl_keyfile=str(key))


if __name__ == "__main__":
    main()
