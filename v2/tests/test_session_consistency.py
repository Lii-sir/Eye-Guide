"""会话创建重试、事务原子性和按用户稳定分页的回归测试。"""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import event, func, select, update
from sqlalchemy.exc import SQLAlchemyError

from eyeguide.adapters.identity_models import AssistSessionRecord, RequestDeduplicationRecord
from eyeguide.adapters.identity_store import IdentityDatabase
from eyeguide.contracts.export import build_openapi
from eyeguide.contracts.models import ServerMessage
from eyeguide.entrypoints.api.v2_app import create_app
from identity_support import TokenFixture, migrate


class SessionConsistencyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tokens = TokenFixture()

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.database = IdentityDatabase("sqlite:///" + (Path(directory.name) / "sessions.db").as_posix())
        self.addCleanup(self.database.close)
        migrate(self.database)
        jwks = self.tokens.mock_jwks()
        jwks.start()
        self.addCleanup(jwks.stop)
        self.client = TestClient(create_app(self.database, self.tokens.verifier))
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)

    def headers(self, subject="alice") -> dict:
        return {"Authorization": "Bearer " + self.tokens.token(subject)}

    def device(self, subject="alice") -> str:
        response = self.client.post("/api/v2/devices", headers=self.headers(subject), json={
            "installation_id": str(uuid4()), "label": "test-phone", "app_version": "0.1.0",
        })
        self.assertEqual(response.status_code, 200)
        return response.json()["device_id"]

    def create(self, device_id, key=None, subject="alice"):
        return self.client.post("/api/v2/assist-sessions", headers={
            **self.headers(subject), "Idempotency-Key": str(key or uuid4()),
        }, json={"device_id": device_id, "protocol_version": "2.0"})

    def counts(self) -> tuple[int, int]:
        with self.database.engine.connect() as connection:
            return (
                connection.scalar(select(func.count()).select_from(AssistSessionRecord)),
                connection.scalar(select(func.count()).select_from(RequestDeduplicationRecord)),
            )

    def test_key_is_required_and_validated(self) -> None:
        device_id = self.device()
        for extra in ({}, {"Idempotency-Key": "invalid"}):
            response = self.client.post("/api/v2/assist-sessions", headers={**self.headers(), **extra},
                                        json={"device_id": device_id, "protocol_version": "2.0"})
            self.assertEqual(response.status_code, 400)
        self.assertEqual(self.counts(), (0, 0))

    def test_same_key_returns_same_session_and_rejects_different_payload(self) -> None:
        first_device, second_device, key = self.device(), self.device(), uuid4()
        first = self.create(first_device, key)
        retry = self.create(first_device, key)
        self.assertEqual(first.status_code, 201)
        self.assertEqual(retry.json(), first.json())
        conflict = self.create(second_device, key)
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(conflict.json()["error"]["code"], "IDEMPOTENCY_CONFLICT")
        self.assertEqual(self.counts(), (1, 1))

    def test_keys_are_scoped_to_owner_and_replays_validate_device(self) -> None:
        alice_device, bob_device, key = self.device(), self.device("bob"), uuid4()
        alice = self.create(alice_device, key).json()
        bob = self.create(bob_device, key, "bob").json()
        self.assertNotEqual(alice["session_id"], bob["session_id"])
        self.assertEqual(self.create(alice_device, key, "bob").status_code, 404)
        self.client.post(f"/api/v2/devices/{alice_device}/revoke", headers=self.headers())
        self.assertEqual(self.create(alice_device, key).status_code, 403)
        self.assertEqual(self.counts(), (2, 2))

    def test_concurrent_retries_create_only_one_record(self) -> None:
        device_id, key = self.device(), uuid4()
        headers = {**self.headers(), "Idempotency-Key": str(key)}

        def send(number):
            return self.client.post("/api/v2/assist-sessions", headers=headers,
                                    json={"device_id": device_id, "protocol_version": "2.0"})

        with ThreadPoolExecutor(max_workers=4) as executor:
            responses = list(executor.map(send, range(4)))
        self.assertTrue(all(response.status_code == 201 for response in responses))
        self.assertEqual(len({response.json()["session_id"] for response in responses}), 1)
        self.assertEqual(self.counts(), (1, 1))

    def test_failed_deduplication_write_rolls_back_session(self) -> None:
        device_id, key = self.device(), uuid4()

        def fail(mapper, connection, record):
            raise SQLAlchemyError("private failure detail")

        event.listen(RequestDeduplicationRecord, "before_insert", fail)
        try:
            response = self.create(device_id, key)
        finally:
            event.remove(RequestDeduplicationRecord, "before_insert", fail)
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("private failure detail", response.text)
        self.assertEqual(self.counts(), (0, 0))
        self.assertEqual(self.create(device_id, key).status_code, 201)
        self.assertEqual(self.counts(), (1, 1))

    def test_key_survives_restart_and_does_not_revive_ended_session(self) -> None:
        device_id, key = self.device(), uuid4()
        session_id = self.create(device_id, key).json()["session_id"]
        self.client.post(f"/api/v2/assist-sessions/{session_id}/stop", headers=self.headers(),
                         json={"reason": "user_stop"})
        with TestClient(create_app(self.database, self.tokens.verifier)) as restarted:
            retry = restarted.post("/api/v2/assist-sessions", headers={
                **self.headers(), "Idempotency-Key": str(key),
            }, json={"device_id": device_id, "protocol_version": "2.0"})
        self.assertEqual(retry.json()["session_id"], session_id)
        self.assertEqual(retry.json()["state"], "ended")
        self.assertEqual(self.counts(), (1, 1))

    def test_key_can_be_reused_after_expiry(self) -> None:
        device_id, key = self.device(), uuid4()
        first = self.create(device_id, key).json()["session_id"]
        now = datetime.now(timezone.utc)
        with self.database.engine.begin() as connection:
            connection.execute(update(RequestDeduplicationRecord).values(
                created_at=now - timedelta(days=2), expires_at=now - timedelta(days=1),
            ))
        second = self.create(device_id, key)
        self.assertEqual(second.status_code, 201)
        self.assertNotEqual(second.json()["session_id"], first)
        self.assertEqual(self.counts(), (2, 1))

    def test_paging_is_stable_for_tied_timestamps_and_newer_inserts(self) -> None:
        device_id = self.device()
        original_ids = {self.create(device_id).json()["session_id"] for number in range(5)}
        with self.database.engine.begin() as connection:
            connection.execute(update(AssistSessionRecord).values(started_at=datetime(2020, 1, 1, tzinfo=timezone.utc)))
        first = self.client.get("/api/v2/assist-sessions?limit=2", headers=self.headers()).json()
        ids = [item["session_id"] for item in first["items"]]
        newer_id = self.create(device_id).json()["session_id"]
        cursor = first["next_cursor"]
        while cursor is not None:
            response = self.client.get("/api/v2/assist-sessions", headers=self.headers(),
                                       params={"limit": 2, "cursor": cursor})
            self.assertEqual(response.status_code, 200)
            page = response.json()
            ids.extend(item["session_id"] for item in page["items"])
            cursor = page["next_cursor"]
        self.assertEqual(ids, sorted(original_ids, reverse=True))
        self.assertNotIn(newer_id, ids)

    def test_invalid_or_foreign_cursors_and_bad_limits_are_rejected(self) -> None:
        alice_id = self.create(self.device()).json()["session_id"]
        bob_id = self.create(self.device("bob"), subject="bob").json()["session_id"]
        for params in ({"limit": 0}, {"limit": 101}, {"cursor": "invalid"},
                       {"cursor": str(uuid4())}, {"cursor": bob_id}):
            response = self.client.get("/api/v2/assist-sessions", headers=self.headers(), params=params)
            self.assertEqual(response.status_code, 400)
        alice = self.client.get("/api/v2/assist-sessions", headers=self.headers()).json()
        self.assertEqual([item["session_id"] for item in alice["items"]], [alice_id])

    def test_canonical_routes_match_contract_and_old_routes_still_work(self) -> None:
        actual = self.client.get("/openapi.json").json()
        for path, methods in build_openapi()["paths"].items():
            for method, operation in methods.items():
                self.assertIn(path, actual["paths"])
                self.assertIn(method, actual["paths"][path])
                success = next(status for status in operation["responses"] if status.startswith("2"))
                self.assertIn(success, actual["paths"][path][method]["responses"])
        create = actual["paths"]["/api/v2/assist-sessions"]["post"]
        self.assertTrue(any(item["name"] == "Idempotency-Key" and item["required"] for item in create["parameters"]))
        session_id = self.create(self.device()).json()["session_id"]
        self.assertEqual(self.client.get(f"/api/v2/sessions/{session_id}", headers=self.headers()).status_code, 200)
        with self.client.websocket_connect(f"/api/v2/assist-sessions/{session_id}/stream", headers=self.headers()) as ws:
            ready = ServerMessage.model_validate(ws.receive_json()).root
            ws.send_json({"type": "session.stop", "protocol_version": "2.0", "session_id": session_id,
                          "connection_id": str(ready.connection_id), "seq": 1, "reason": "user_stop"})
            self.assertEqual(ws.receive_json()["type"], "session.stopped")
