"""新用户/设备接口：真实签名验证、真实迁移、隔离的本地测试数据库。"""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tempfile
import unittest
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import func, select, update

from eyeguide.adapters.identity_models import DeviceRecord, UserRecord
from eyeguide.adapters.identity_store import IdentityDatabase
from eyeguide.application.identity_service import IdentityService
from eyeguide.contracts.models import DeviceView, ErrorResponse, UserView
from eyeguide.domain.identity import VerifiedIdentity
from eyeguide.entrypoints.api.v2_app import create_app
from identity_support import ISSUER, TokenFixture, migrate


class IdentityApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tokens = TokenFixture()

    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        path = Path(self.directory.name) / "identity.sqlite3"
        self.database = IdentityDatabase("sqlite+pysqlite:///" + path.as_posix())
        self.addCleanup(self.database.close)
        migrate(self.database)
        self.jwks = self.tokens.mock_jwks()
        self.jwks.start()
        self.addCleanup(self.jwks.stop)
        self.client = TestClient(create_app(self.database, self.tokens.verifier))
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)

    def headers(self, subject="alice") -> dict:
        return {"Authorization": "Bearer " + self.tokens.token(subject)}

    def register(self, subject="alice", installation_id=None):
        return self.client.post("/api/v2/devices", headers=self.headers(subject), json={
            "installation_id": str(installation_id or uuid4()), "label": "Android test", "app_version": "0.1.0",
        })

    def test_requires_bearer_header(self) -> None:
        for path in ("/api/v2/me", "/api/v2/me?access_token=" + self.tokens.token()):
            response = self.client.get(path)
            self.assertEqual(response.status_code, 401)
            self.assertEqual(response.headers["www-authenticate"], "Bearer")
            ErrorResponse.model_validate(response.json())

    def test_user_and_registration_are_stable(self) -> None:
        first = self.client.get("/api/v2/me", headers=self.headers())
        second = self.client.get("/api/v2/me", headers=self.headers())
        UserView.model_validate(first.json())
        self.assertEqual(first.json(), second.json())
        installation = uuid4()
        first_device = self.register(installation_id=installation)
        second_device = self.register(installation_id=installation)
        self.assertEqual(first_device.status_code, 200)
        DeviceView.model_validate(first_device.json())
        self.assertEqual(first_device.json(), second_device.json())
        self.assertEqual(first_device.json()["user_id"], first.json()["user_id"])

    def test_same_installation_does_not_share_ownership_between_users(self) -> None:
        installation = uuid4()
        alice = self.register("alice", installation).json()
        bob = self.register("bob", installation).json()
        self.assertNotEqual(alice["user_id"], bob["user_id"])
        self.assertNotEqual(alice["device_id"], bob["device_id"])
        response = self.client.post(f"/api/v2/devices/{alice['device_id']}/revoke", headers=self.headers("bob"))
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["error"]["code"], "NOT_FOUND")

    def test_revoke_is_idempotent_and_reregistration_stays_revoked(self) -> None:
        installation = uuid4()
        device_id = self.register(installation_id=installation).json()["device_id"]
        first = self.client.post(f"/api/v2/devices/{device_id}/revoke", headers=self.headers())
        second = self.client.post(f"/api/v2/devices/{device_id}/revoke", headers=self.headers())
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.json(), second.json())
        self.assertEqual(first.json()["state"], "revoked")
        response = self.register(installation_id=installation)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["error"]["code"], "DEVICE_REVOKED")

    def test_disabled_user_is_rejected(self) -> None:
        self.client.get("/api/v2/me", headers=self.headers())
        with self.database.engine.begin() as connection:
            connection.execute(update(UserRecord).values(state="disabled"))
        self.assertEqual(self.client.get("/api/v2/me", headers=self.headers()).status_code, 403)
        self.assertEqual(self.register().status_code, 403)

    def test_owner_injection_and_invalid_ids_are_sanitized(self) -> None:
        response = self.client.post("/api/v2/devices", headers=self.headers(), json={
            "installation_id": str(uuid4()), "label": "private-label", "app_version": "0.1.0", "user_id": str(uuid4()),
        })
        self.assertEqual(response.status_code, 400)
        self.assertNotIn("private-label", response.text)
        response = self.client.post("/api/v2/devices/not-a-uuid/revoke", headers=self.headers())
        self.assertEqual(response.status_code, 400)
        ErrorResponse.model_validate(response.json())

    def test_write_failure_rolls_back_new_user_and_is_not_reported_as_success(self) -> None:
        with self.database.engine.begin() as connection:
            DeviceRecord.__table__.drop(connection)
        response = self.register()
        self.assertEqual(response.status_code, 503)
        ErrorResponse.model_validate(response.json())
        self.assertNotIn("INSERT", response.text)
        with self.database.engine.connect() as connection:
            self.assertEqual(connection.scalar(select(func.count()).select_from(UserRecord)), 0)

    def test_concurrent_registration_keeps_one_installation(self) -> None:
        installation = uuid4()
        service = IdentityService(self.database)
        identity = VerifiedIdentity(ISSUER, "alice")
        with ThreadPoolExecutor(max_workers=4) as executor:
            devices = list(executor.map(
                lambda number: service.register_device(identity, installation, "phone", "0.1.0"), range(4)
            ))
        self.assertEqual(len({device.device_id for device in devices}), 1)
        with self.database.engine.connect() as connection:
            self.assertEqual(connection.scalar(select(func.count()).select_from(DeviceRecord)), 1)

    def test_identity_persists_across_app_restart(self) -> None:
        original = self.client.get("/api/v2/me", headers=self.headers()).json()
        with TestClient(create_app(self.database, self.tokens.verifier)) as restarted:
            self.assertEqual(restarted.get("/api/v2/me", headers=self.headers()).json(), original)
