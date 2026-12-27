"""验证 2.0 已鉴权会话的创建、归属隔离与 WebSocket 实时帧流契约。"""

from __future__ import annotations

import base64
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError

from eyeguide.adapters.fake import FakeVisionPipeline, SystemClock
from eyeguide.adapters.identity_store import IdentityDatabase
from eyeguide.contracts.models import ServerMessage, SessionView
from eyeguide.entrypoints.api.v2_app import create_app
from eyeguide.runtime.session_manager import SessionManager
from identity_support import TokenFixture, migrate


class V2SessionApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        db_path = Path(self._tmp.name) / "v2_sessions.db"
        self.database = IdentityDatabase(f"sqlite:///{db_path.as_posix()}")
        migrate(self.database)
        self.tokens = TokenFixture()
        self._jwks_patch = self.tokens.mock_jwks()
        self._jwks_patch.start()
        self.app = create_app(database=self.database, verifier=self.tokens.verifier)
        self.client = TestClient(self.app)

    def tearDown(self) -> None:
        self.client.close()
        self._jwks_patch.stop()
        self.database.close()
        self._tmp.cleanup()

    def _headers(self, subject: str = "alice") -> dict[str, str]:
        return {"Authorization": f"Bearer {self.tokens.token(subject=subject)}"}

    def _register_device(self, subject: str = "alice") -> str:
        resp = self.client.post(
            "/api/v2/devices",
            headers=self._headers(subject),
            json={"installation_id": str(uuid4()), "label": "Pixel", "app_version": "0.1.0"},
        )
        self.assertEqual(resp.status_code, 200)
        return resp.json()["device_id"]

    def test_v2_session_websocket_roundtrip_matches_contract(self) -> None:
        device_id = self._register_device("alice")
        headers = self._headers("alice")

        created = self.client.post(
            "/api/v2/sessions",
            headers=headers,
            json={"device_id": device_id, "protocol_version": "2.0"},
        )
        self.assertEqual(created.status_code, 200)
        session = SessionView.model_validate(created.json())
        self.assertEqual(session.state, "created")

        with self.client.websocket_connect(
            f"/api/v2/sessions/{session.session_id}/stream",
            headers=headers,
        ) as ws:
            ready = ServerMessage.model_validate(ws.receive_json()).root
            self.assertEqual(ready.type, "session.ready")
            connection_id = str(ready.connection_id)

            nonce = str(uuid4())
            ws.send_json({
                "type": "ping",
                "protocol_version": "2.0",
                "session_id": str(session.session_id),
                "connection_id": connection_id,
                "seq": 1,
                "nonce": nonce,
            })
            pong = ServerMessage.model_validate(ws.receive_json()).root
            self.assertEqual(pong.type, "pong")
            self.assertEqual(str(pong.nonce), nonce)

            frame_id = str(uuid4())
            ws.send_json({
                "type": "sensor.frame",
                "protocol_version": "2.0",
                "session_id": str(session.session_id),
                "connection_id": connection_id,
                "seq": 2,
                "frame_id": frame_id,
                "captured_elapsed_ms": 12345.5,
                "width": 640,
                "height": 480,
                "image_jpeg_b64": base64.b64encode(b"fake-jpeg-bytes").decode("ascii"),
            })
            accepted = ServerMessage.model_validate(ws.receive_json()).root
            self.assertEqual(accepted.type, "frame.accepted")
            self.assertEqual(str(accepted.frame_id), frame_id)

            result = ServerMessage.model_validate(ws.receive_json()).root
            self.assertEqual(result.type, "frame.result")
            self.assertEqual(str(result.frame_id), frame_id)
            self.assertEqual(result.captured_elapsed_ms, 12345.5)
            self.assertEqual(result.status, "ok")

            ws.send_json({
                "type": "session.stop",
                "protocol_version": "2.0",
                "session_id": str(session.session_id),
                "connection_id": connection_id,
                "seq": 3,
                "reason": "user_stop",
            })
            stopped = ServerMessage.model_validate(ws.receive_json()).root
            self.assertEqual(stopped.type, "session.stopped")
            self.assertEqual(stopped.state, "ended")

        fetched = self.client.get(f"/api/v2/sessions/{session.session_id}", headers=headers)
        self.assertEqual(fetched.status_code, 200)
        ended = SessionView.model_validate(fetched.json())
        self.assertEqual(ended.state, "ended")
        self.assertEqual(ended.end_reason, "user_stop")
        self.assertIsNotNone(ended.summary)
        self.assertEqual(ended.summary.frames_received, 1)
        self.assertEqual(ended.summary.frames_processed, 1)

    def test_session_ownership_and_revoked_device_are_enforced(self) -> None:
        alice_device = self._register_device("alice")
        bob_headers = self._headers("bob")

        # 用户 B 不能使用用户 A 的设备创建会话
        forbidden_create = self.client.post(
            "/api/v2/sessions",
            headers=bob_headers,
            json={"device_id": alice_device, "protocol_version": "2.0"},
        )
        self.assertEqual(forbidden_create.status_code, 404)

        # 用户 A 创建会话后，用户 B 不能查看或停止
        alice_headers = self._headers("alice")
        created = self.client.post(
            "/api/v2/sessions",
            headers=alice_headers,
            json={"device_id": alice_device, "protocol_version": "2.0"},
        )
        session_id = created.json()["session_id"]
        self.assertEqual(
            self.client.get(f"/api/v2/sessions/{session_id}", headers=bob_headers).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(
                f"/api/v2/sessions/{session_id}/stop",
                headers=bob_headers,
                json={"reason": "user_stop"},
            ).status_code,
            404,
        )

        # 撤销设备后不能再创建新会话
        self.assertEqual(
            self.client.post(f"/api/v2/devices/{alice_device}/revoke", headers=alice_headers).status_code,
            200,
        )
        revoked_create = self.client.post(
            "/api/v2/sessions",
            headers=alice_headers,
            json={"device_id": alice_device, "protocol_version": "2.0"},
        )
        self.assertEqual(revoked_create.status_code, 403)
        self.assertEqual(revoked_create.json()["error"]["code"], "DEVICE_REVOKED")

    def test_foreign_stop_does_not_interrupt_active_runtime(self) -> None:
        """404 不仅要保护记录，也必须保证他人的活动帧处理没有被提前停止。"""
        manager = SessionManager(FakeVisionPipeline, SystemClock())
        app = create_app(database=self.database, verifier=self.tokens.verifier, session_manager=manager)
        # HTTP 与 WebSocket 共用一个事件循环，模拟同一服务实例上的并发请求。
        with TestClient(app) as client:
            alice_headers = self._headers("alice")
            device_id = self._register_device("alice")
            created = client.post("/api/v2/sessions", headers=alice_headers, json={
                "device_id": device_id, "protocol_version": "2.0",
            })
            session_id = created.json()["session_id"]
            with client.websocket_connect(f"/api/v2/sessions/{session_id}/stream", headers=alice_headers) as ws:
                ready = ws.receive_json()
                self.assertEqual(manager.active_count, 1)
                response = client.post(f"/api/v2/sessions/{session_id}/stop",
                                       headers=self._headers("bob"), json={"reason": "user_stop"})
                self.assertEqual(response.status_code, 404)
                self.assertEqual(response.json()["error"]["code"], "NOT_FOUND")
                self.assertEqual(manager.active_count, 1, "越权请求不能停止他人的运行任务")
                current = client.get(f"/api/v2/sessions/{session_id}", headers=alice_headers)
                self.assertEqual(current.json()["state"], "active")

                # 数据库无法验证归属时应拒绝操作，而不是先停任务再返回错误。
                with patch("eyeguide.adapters.identity_store.SqlIdentityRepository.get_assist_session",
                           side_effect=SQLAlchemyError("private storage detail")):
                    unavailable = client.post(f"/api/v2/sessions/{session_id}/stop",
                                              headers=alice_headers, json={"reason": "user_stop"})
                self.assertEqual(unavailable.status_code, 503)
                self.assertNotIn("private storage detail", unavailable.text)
                self.assertEqual(manager.active_count, 1)

                frame_id = str(uuid4())
                ws.send_json({
                    "type": "sensor.frame", "protocol_version": "2.0", "session_id": session_id,
                    "connection_id": ready["connection_id"], "seq": 1, "frame_id": frame_id,
                    "captured_elapsed_ms": 1000.0, "width": 2, "height": 2,
                    "image_jpeg_b64": base64.b64encode(b"test-frame").decode("ascii"),
                })
                self.assertEqual(ws.receive_json()["type"], "frame.accepted")
                result = ServerMessage.model_validate(ws.receive_json()).root
                self.assertEqual(str(result.frame_id), frame_id)

                ws.send_json({
                    "type": "session.stop", "protocol_version": "2.0", "session_id": session_id,
                    "connection_id": ready["connection_id"], "seq": 2, "reason": "user_stop",
                })
                self.assertEqual(ws.receive_json()["type"], "session.stopped")
            ended = client.get(f"/api/v2/sessions/{session_id}", headers=alice_headers).json()
            self.assertEqual(ended["summary"]["frames_processed"], 1)
            self.assertEqual(ended["end_reason"], "user_stop")

    def test_owner_can_stop_active_runtime_and_retry(self) -> None:
        """提前校验不能破坏合法停止，重复请求仍应返回同一个终态。"""
        manager = SessionManager(FakeVisionPipeline, SystemClock())
        app = create_app(database=self.database, verifier=self.tokens.verifier, session_manager=manager)
        with TestClient(app) as client:
            headers = self._headers("alice")
            device_id = self._register_device("alice")
            session_id = client.post("/api/v2/sessions", headers=headers, json={
                "device_id": device_id, "protocol_version": "2.0",
            }).json()["session_id"]
            with client.websocket_connect(f"/api/v2/sessions/{session_id}/stream", headers=headers) as ws:
                ws.receive_json()
                first = client.post(f"/api/v2/sessions/{session_id}/stop", headers=headers,
                                    json={"reason": "user_stop"})
                self.assertEqual(first.status_code, 200)
                self.assertEqual(first.json()["state"], "ended")
                self.assertEqual(manager.active_count, 0)
                repeated = client.post(f"/api/v2/sessions/{session_id}/stop", headers=headers,
                                       json={"reason": "user_stop"})
                self.assertEqual(repeated.json(), first.json())

    def test_settings_revision_conflict_and_restart_persistence(self) -> None:
        headers = self._headers("alice")

        # 初始偏好为默认 revision=0
        initial = self.client.get("/api/v2/settings", headers=headers)
        self.assertEqual(initial.status_code, 200)
        self.assertEqual(initial.json()["revision"], 0)

        # 更新到 revision=1
        updated = self.client.put(
            "/api/v2/settings",
            headers=headers,
            json={
                "expected_revision": 0,
                "values": {"speech_enabled": False, "speech_rate": 1.25, "reminder_detail": "detailed"},
            },
        )
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.json()["revision"], 1)

        # 使用旧版本写入应返回 409 REVISION_CONFLICT
        conflict = self.client.put(
            "/api/v2/settings",
            headers=headers,
            json={
                "expected_revision": 0,
                "values": {"speech_enabled": True, "speech_rate": 1.0, "reminder_detail": "normal"},
            },
        )
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(conflict.json()["error"]["code"], "REVISION_CONFLICT")

        # 创建并结束一个会话，随后重建应用实例验证持久化读回
        device_id = self._register_device("alice")
        created = self.client.post(
            "/api/v2/sessions",
            headers=headers,
            json={"device_id": device_id, "protocol_version": "2.0"},
        )
        session_id = created.json()["session_id"]
        self.assertEqual(
            self.client.post(
                f"/api/v2/sessions/{session_id}/stop",
                headers=headers,
                json={"reason": "user_stop"},
            ).status_code,
            200,
        )

        restarted_app = create_app(database=self.database, verifier=self.tokens.verifier)
        with TestClient(restarted_app) as restarted_client:
            reloaded_settings = restarted_client.get("/api/v2/settings", headers=headers)
            self.assertEqual(reloaded_settings.status_code, 200)
            self.assertEqual(reloaded_settings.json()["revision"], 1)
            self.assertEqual(reloaded_settings.json()["values"]["reminder_detail"], "detailed")

            reloaded_sessions = restarted_client.get("/api/v2/sessions", headers=headers)
            self.assertEqual(reloaded_sessions.status_code, 200)
            items = reloaded_sessions.json()["items"]
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0]["session_id"], session_id)
            self.assertEqual(items[0]["state"], "ended")


if __name__ == "__main__":
    unittest.main()
