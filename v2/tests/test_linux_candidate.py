"""交付模板/就绪门控的少量离线检查；不运行PG、IdP、Linux服务或TLS握手。"""

from io import BytesIO
import json
from pathlib import Path
import sys
import tempfile
import unittest

from eyeguide.operations.deployment import validate_database_tls

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"scripts"))
from check_linux_candidate import inspect_templates
from register_model_assets import validate_target
from wait_service_ready import wait_ready


class Response(BytesIO):
    def __init__(self, status, value):
        super().__init__(json.dumps(value).encode()); self.status = status


class LinuxCandidateTests(unittest.TestCase):
    def test_templates_match_entrypoints_but_are_not_deployment_readiness(self):
        result = inspect_templates()
        self.assertTrue(result["template_valid"])
        self.assertFalse(result["deployment_ready"])
        self.assertFalse(result["runtime_network_checks_run"])

    def test_readiness_waits_for_true_or_matching_issuer_and_rejects_remote_or_http(self):
        now = [0.]
        class Opener:
            calls = 0
            def open(self, address, timeout):
                self.calls += 1
                return Response(503, {"ready": False}) if self.calls == 1 else Response(200, {"ready": True})
        opener = Opener()
        self.assertTrue(wait_ready("https://127.0.0.1:8443", None, 3, opener=opener,
            clock=lambda: now[0], sleep=lambda n: now.__setitem__(0, now[0]+n)))
        self.assertEqual(opener.calls, 2)
        class IdentityOpener:
            def open(self, address, timeout):
                return Response(200, {"issuer": "https://identity.example.invalid/realms/eyeguide"})
        self.assertTrue(wait_ready("https://127.0.0.1:8444", None, 3,
            issuer="https://identity.example.invalid/realms/eyeguide", opener=IdentityOpener()))
        for bad in ("http://127.0.0.1:8443", "https://remote.example.invalid"):
            with self.assertRaises(ValueError): wait_ready(bad, None, 1, opener=opener)

    def test_external_asset_target_is_explicit_and_cannot_overwrite_foreign_directory(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder)/"assets"
            with self.assertRaises(ValueError): validate_target(target)
            validate_target(target, True)
            target.mkdir(); (target/"private.txt").write_text("keep")
            with self.assertRaises(ValueError): validate_target(target, True)
            self.assertEqual((target/"private.txt").read_text(), "keep")

    def test_database_preflight_refuses_tls_downgrade_without_connecting(self):
        with tempfile.TemporaryDirectory() as folder:
            ca = Path(folder)/"public-ca.crt"; ca.write_text("file-existence-only-not-a-handshake")
            base = "postgresql+psycopg://role:placeholder@127.0.0.1:5432/eyeguide"
            with self.assertRaises(ValueError): validate_database_tls(base)
            with self.assertRaises(ValueError): validate_database_tls(base+"?sslmode=require")
            values = validate_database_tls(base+"?sslmode=verify-full&sslrootcert="+ca.as_posix())
            self.assertEqual(values["sslmode"], "verify-full")
