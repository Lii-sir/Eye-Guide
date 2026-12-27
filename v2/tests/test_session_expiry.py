"""只回收确定未建流的会话，不能按年龄误结束仍在运行的实例会话。"""

from pathlib import Path
from datetime import datetime, timedelta, timezone
import tempfile
import time
import unittest
from unittest.mock import patch
from uuid import UUID, uuid4

from fastapi import WebSocket
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from starlette.websockets import WebSocketDisconnect

from eyeguide.adapters.identity_models import AssistSessionRecord
from eyeguide.adapters.identity_store import IdentityDatabase
from eyeguide.application.session_lifetime import SessionLifetimePolicy
from eyeguide.entrypoints.api.v2_app import create_app
from identity_support import TokenFixture, migrate
from test_connection_guard import ManualClock


class SessionExpiryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.database = IdentityDatabase("sqlite:///" + (Path(directory.name) / "expiry.db").as_posix())
        self.addCleanup(self.database.close)
        migrate(self.database)
        self.tokens = TokenFixture()
        jwks = self.tokens.mock_jwks()
        jwks.start()
        self.addCleanup(jwks.stop)
        self.headers = {"Authorization": "Bearer " + self.tokens.token()}
        self.clock = ManualClock()

    def session(self, client, headers=None, key=None, return_device=False):
        headers = headers or self.headers
        device_id = client.post("/api/v2/devices", headers=headers, json={
            "installation_id": str(uuid4()), "label": "phone", "app_version": "0.1.0",
        }).json()["device_id"]
        session_id = client.post("/api/v2/assist-sessions", headers={
            **headers, "Idempotency-Key": str(key or uuid4()),
        }, json={"device_id": device_id, "protocol_version": "2.0"}).json()["session_id"]
        return (device_id, session_id) if return_device else session_id

    def states(self):
        with self.database.engine.connect() as connection:
            rows = connection.execute(select(AssistSessionRecord.id, AssistSessionRecord.state, AssistSessionRecord.end_reason))
            return {str(row.id): (row.state, row.end_reason) for row in rows}

    def test_created_session_expires_without_becoming_active(self):
        with TestClient(create_app(self.database, self.tokens.verifier, clock=self.clock)) as client:
            session_id = self.session(client)
            self.clock.wall += 61_000
            response = client.get(f"/api/v2/assist-sessions/{session_id}", headers=self.headers)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["state"], "interrupted")
            self.assertEqual(response.json()["end_reason"], "start_timeout")

    def test_expired_session_cannot_connect_but_fresh_session_can(self):
        with TestClient(create_app(self.database, self.tokens.verifier, clock=self.clock)) as client:
            session_id = self.session(client)
            self.clock.wall += 60_000
            with self.assertRaises(WebSocketDisconnect):
                with client.websocket_connect(f"/api/v2/assist-sessions/{session_id}/stream", headers=self.headers):
                    pass
            self.assertEqual(self.states()[session_id], ("interrupted", "start_timeout"))
            new_id = self.session(client)
            with client.websocket_connect(f"/api/v2/assist-sessions/{new_id}/stream", headers=self.headers) as ws:
                ready = ws.receive_json()
                ws.send_json({"type": "session.stop", "protocol_version": "2.0", "session_id": new_id,
                              "connection_id": ready["connection_id"], "seq": 1, "reason": "user_stop"})
                self.assertEqual(ws.receive_json()["state"], "ended")

    def test_handshake_crossing_deadline_does_not_activate(self):
        original = WebSocket.accept

        async def delayed_accept(socket, *args, **kwargs):
            self.clock.wall += 61_000
            return await original(socket, *args, **kwargs)

        with TestClient(create_app(self.database, self.tokens.verifier, clock=self.clock)) as client:
            session_id = self.session(client)
            with patch.object(WebSocket, "accept", delayed_accept):
                with client.websocket_connect(f"/api/v2/assist-sessions/{session_id}/stream", headers=self.headers) as ws:
                    with self.assertRaises(WebSocketDisconnect):
                        ws.receive_json()
            self.assertEqual(self.states()[session_id], ("interrupted", "start_timeout"))

    def test_startup_recovers_only_unconnected_records_not_unknown_live_instances(self):
        with TestClient(create_app(self.database, self.tokens.verifier, clock=self.clock)) as client:
            created_id, active_id, stopping_id = (self.session(client) for number in range(3))
        with self.database.engine.begin() as connection:
            connection.execute(update(AssistSessionRecord).where(AssistSessionRecord.id == UUID(active_id)).values(state="active"))
            connection.execute(update(AssistSessionRecord).where(AssistSessionRecord.id == UUID(stopping_id)).values(state="stopping"))
        self.clock.wall += 61_000
        with TestClient(create_app(self.database, self.tokens.verifier, clock=self.clock)):
            states = self.states()
            self.assertEqual(states[created_id], ("interrupted", "start_timeout"))
            self.assertEqual(states[active_id], ("active", None))
            self.assertEqual(states[stopping_id], ("stopping", None))

    def test_periodic_expiry_runs_without_http_reads(self):
        policy = SessionLifetimePolicy(connect_timeout_seconds=0.1, sweep_interval_seconds=0.025)
        with TestClient(create_app(self.database, self.tokens.verifier, clock=self.clock,
                                  session_lifetime_policy=policy)) as client:
            session_id = self.session(client)
            self.clock.wall += 200
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline:
                state = self.states()[session_id]
                if state[0] == "interrupted":
                    break
                time.sleep(0.01)
            self.assertEqual(state, ("interrupted", "start_timeout"))

    def test_expired_idempotent_retry_does_not_create_or_revive_session(self):
        with TestClient(create_app(self.database, self.tokens.verifier, clock=self.clock)) as client:
            key = uuid4()
            device_id, session_id = self.session(client, key=key, return_device=True)
            self.clock.wall += 61_000
            response = client.post("/api/v2/assist-sessions", headers={**self.headers, "Idempotency-Key": str(key)},
                                   json={"device_id": device_id, "protocol_version": "2.0"})
            self.assertEqual(response.status_code, 201)
            self.assertEqual(response.json()["session_id"], session_id)
            self.assertEqual(response.json()["end_reason"], "start_timeout")
            self.assertEqual(len(self.states()), 1)

    def test_lazy_expiry_only_mutates_authenticated_owner(self):
        policy = SessionLifetimePolicy(sweep_interval_seconds=60)
        bob = {"Authorization": "Bearer " + self.tokens.token("bob")}
        with TestClient(create_app(self.database, self.tokens.verifier, clock=self.clock,
                                  session_lifetime_policy=policy)) as client:
            alice_id, bob_id = self.session(client), self.session(client, bob)
            self.clock.wall += 61_000
            response = client.get("/api/v2/assist-sessions", headers=self.headers).json()
            self.assertEqual([item["session_id"] for item in response["items"]], [alice_id])
            self.assertEqual(self.states()[alice_id], ("interrupted", "start_timeout"))
            self.assertEqual(self.states()[bob_id], ("created", None))

    def test_expiry_and_activation_are_conditional_on_created_state(self):
        with TestClient(create_app(self.database, self.tokens.verifier, clock=self.clock)) as client:
            device_id, first = self.session(client, return_device=True)
            user_id = UUID(client.get("/api/v2/me", headers=self.headers).json()["user_id"])
            now = datetime.fromtimestamp(self.clock.wall / 1000, tz=timezone.utc)
            with self.database.transaction() as repository:
                repository.expire_unconnected_sessions(now, now + timedelta(seconds=60), user_id)
                self.assertIsNone(repository.mark_assist_session_active(user_id, UUID(first), created_after=now))
            second = self.session(client)
            with self.database.transaction() as repository:
                record = repository.mark_assist_session_active(user_id, UUID(second), created_after=now - timedelta(seconds=1))
                self.assertEqual(record.state, "active")
                self.assertEqual(repository.expire_unconnected_sessions(now, now + timedelta(seconds=60), user_id), 0)
