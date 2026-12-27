"""真实图像校验与资源限制，不以 Base64 字符串合法代替图片合法。"""

import base64
import asyncio
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from PIL import Image
from starlette.websockets import WebSocketDisconnect
from starlette.testclient import WebSocketDenialResponse

from eyeguide.adapters.fake import SystemClock
from eyeguide.adapters.frame_validation import validate_jpeg
from eyeguide.adapters.identity_store import IdentityDatabase
from eyeguide.contracts.examples import JPEG_B64
from eyeguide.domain.identity import IdentityError
from eyeguide.entrypoints.api.incoming_message import IncomingMessageError, read_client_message
from eyeguide.entrypoints.api.v2_app import create_app
from eyeguide.entrypoints.api.v2_sessions import DEFAULT_LIMITS
from eyeguide.runtime.connection_admission import ResourceLimits, UserQuota
from eyeguide.runtime.connection_lease import ConnectionPolicy
from eyeguide.runtime.session_manager import SessionManager
from identity_support import TokenFixture, migrate
from test_session_stopping import BlockingVision


JPEG = base64.b64decode(JPEG_B64)


def make_image(size=(2, 2), format="JPEG", orientation=None):
    output = BytesIO()
    options = {}
    if orientation is not None:
        exif = Image.Exif()
        exif[274] = orientation
        options["exif"] = exif
    Image.new("RGB", size, (128, 128, 128)).save(output, format=format, **options)
    return output.getvalue()


class FrameValidationTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.database = IdentityDatabase("sqlite:///" + (Path(directory.name) / "images.db").as_posix())
        self.addCleanup(self.database.close)
        migrate(self.database)
        self.tokens = TokenFixture()
        jwks = self.tokens.mock_jwks()
        jwks.start()
        self.addCleanup(jwks.stop)
        self.headers = {"Authorization": "Bearer " + self.tokens.token()}

    def session(self, client, headers=None):
        headers = headers or self.headers
        device_id = client.post("/api/v2/devices", headers=headers, json={
            "installation_id": str(uuid4()), "label": "phone", "app_version": "0.1.0",
        }).json()["device_id"]
        return client.post("/api/v2/assist-sessions", headers={
            **headers, "Idempotency-Key": str(uuid4()),
        }, json={"device_id": device_id, "protocol_version": "2.0"}).json()["session_id"]

    def frame(self, ready, data, seq=1, width=2, height=2):
        return {"type": "sensor.frame", "protocol_version": "2.0", "session_id": ready["session_id"],
                "connection_id": ready["connection_id"], "seq": seq, "frame_id": str(uuid4()),
                "captured_elapsed_ms": 1000.0, "width": width, "height": height,
                "image_jpeg_b64": base64.b64encode(data).decode("ascii")}

    def stop(self, ws, ready, seq):
        ws.send_json({"type": "session.stop", "protocol_version": "2.0", "session_id": ready["session_id"],
                      "connection_id": ready["connection_id"], "seq": seq, "reason": "user_stop"})
        return ws.receive_json()

    def assert_closed(self, ws, code):
        with self.assertRaises(WebSocketDisconnect) as caught:
            ws.receive_json()
        self.assertEqual(caught.exception.code, code)

    def test_non_image_bytes_are_rejected_before_acceptance(self):
        with TestClient(create_app(self.database, self.tokens.verifier)) as client:
            session_id = self.session(client)
            with client.websocket_connect(f"/api/v2/assist-sessions/{session_id}/stream", headers=self.headers) as ws:
                ready = ws.receive_json()
                ws.send_json(self.frame(ready, b"not-a-jpeg"))
                response = ws.receive_json()
                self.assertEqual(response["type"], "error")
                self.assertEqual(response["error"]["code"], "BAD_FRAME")

    def test_invalid_images_release_quota_and_valid_image_can_recover(self):
        limits = DEFAULT_LIMITS.model_copy(update={"max_width": 4, "max_height": 4, "max_pixels": 16,
                                                  "upload_fps_limit": 60})
        app = create_app(self.database, self.tokens.verifier, session_limits=limits)
        with TestClient(app) as client:
            session_id = self.session(client)
            with client.websocket_connect(f"/api/v2/assist-sessions/{session_id}/stream", headers=self.headers) as ws:
                ready = ws.receive_json()
                cases = [(b"not-jpeg", 2, "BAD_FRAME"), (make_image(format="PNG"), 2, "BAD_FRAME"),
                         (JPEG[:60] + b"\xff\xd9", 2, "BAD_FRAME"), (JPEG, 3, "BAD_FRAME"),
                         (make_image((20, 20)), 2, "FRAME_TOO_LARGE"),
                         (make_image(orientation=6), 2, "BAD_FRAME")]
                for seq, (data, width, code) in enumerate(cases, 1):
                    ws.send_json(self.frame(ready, data, seq, width=width))
                    self.assertEqual(ws.receive_json()["error"]["code"], code)
                    self.assertEqual(app.state.resource_budget.images.active_count, 0)
                invalid = self.frame(ready, JPEG, 7)
                invalid["image_jpeg_b64"] = "%%%invalid"
                ws.send_json(invalid)
                self.assertEqual(ws.receive_json()["error"]["code"], "BAD_FRAME")
                self.assertEqual(app.state.resource_budget.images.active_count, 0)
                ws.send_json(self.frame(ready, JPEG, 8))
                self.assertEqual(ws.receive_json()["type"], "frame.accepted")
                self.assertEqual(ws.receive_json()["type"], "frame.result")
                self.assertEqual(self.stop(ws, ready, 9)["state"], "ended")
            summary = client.get(f"/api/v2/assist-sessions/{session_id}", headers=self.headers).json()["summary"]
            self.assertEqual(summary["frames_received"], 1)

    def test_oversized_message_is_rejected_before_json_parse_and_slot_recovers(self):
        resources = ResourceLimits(max_connections=1, max_user_connections=1)
        policy = ConnectionPolicy(max_message_bytes=2048)
        app = create_app(self.database, self.tokens.verifier, resource_limits=resources, connection_policy=policy)
        with TestClient(app) as client:
            session_id = self.session(client)
            with client.websocket_connect(f"/api/v2/assist-sessions/{session_id}/stream", headers=self.headers) as ws:
                ws.receive_json()
                ws.send_text(" " * 2049)
                self.assertEqual(ws.receive_json()["error"]["code"], "FRAME_TOO_LARGE")
                self.assert_closed(ws, 1009)
            next_id = self.session(client)
            with client.websocket_connect(f"/api/v2/assist-sessions/{next_id}/stream", headers=self.headers) as ws:
                self.assertEqual(self.stop(ws, ws.receive_json(), 1)["state"], "ended")

    def test_invalid_json_does_not_consume_sequence_and_binary_is_rejected(self):
        with TestClient(create_app(self.database, self.tokens.verifier)) as client:
            session_id = self.session(client)
            with client.websocket_connect(f"/api/v2/assist-sessions/{session_id}/stream", headers=self.headers) as ws:
                ready = ws.receive_json()
                ws.send_text("{")
                self.assertEqual(ws.receive_json()["error"]["code"], "BAD_MESSAGE")
                ws.send_json({"type": "ping", "protocol_version": "2.0", "session_id": session_id,
                              "connection_id": ready["connection_id"], "seq": 1, "nonce": str(uuid4())})
                self.assertEqual(ws.receive_json()["type"], "pong")
                ws.send_bytes(b"not-a-text-message")
                self.assertEqual(ws.receive_json()["error"]["code"], "BAD_MESSAGE")
                self.assert_closed(ws, 1003)

    def test_global_and_user_connection_quotas_release_after_stop(self):
        limits = ResourceLimits(max_connections=2, max_user_connections=1)
        bob = {"Authorization": "Bearer " + self.tokens.token("bob")}
        charlie = {"Authorization": "Bearer " + self.tokens.token("charlie")}
        with TestClient(create_app(self.database, self.tokens.verifier, resource_limits=limits)) as client:
            alice_id, another_alice = self.session(client), self.session(client)
            bob_id, charlie_id = self.session(client, bob), self.session(client, charlie)
            with client.websocket_connect(f"/api/v2/assist-sessions/{alice_id}/stream", headers=self.headers) as alice_ws:
                alice_ready = alice_ws.receive_json()
                with self.assertRaises(WebSocketDenialResponse) as denied:
                    with client.websocket_connect(f"/api/v2/assist-sessions/{another_alice}/stream", headers=self.headers):
                        pass
                self.assertEqual(denied.exception.status_code, 429)
                self.assertEqual(denied.exception.json()["error"]["code"], "BUSY")
                with client.websocket_connect(f"/api/v2/assist-sessions/{bob_id}/stream", headers=bob) as bob_ws:
                    bob_ready = bob_ws.receive_json()
                    with self.assertRaises(WebSocketDenialResponse) as denied:
                        with client.websocket_connect(f"/api/v2/assist-sessions/{charlie_id}/stream", headers=charlie):
                            pass
                    self.assertEqual(denied.exception.status_code, 429)
                    self.stop(bob_ws, bob_ready, 1)
                with client.websocket_connect(f"/api/v2/assist-sessions/{charlie_id}/stream", headers=charlie) as ws:
                    self.assertEqual(self.stop(ws, ws.receive_json(), 1)["state"], "ended")
                self.stop(alice_ws, alice_ready, 1)

    def test_image_quotas_are_released_only_when_validation_really_returns(self):
        resources = ResourceLimits(max_connections=2, max_image_validations=1, max_user_image_validations=1)
        policy = ConnectionPolicy(image_validation_timeout_seconds=0.05)
        started, release = threading.Event(), threading.Event()
        original = validate_jpeg

        def slow(data, *args):
            started.set()
            if not release.wait(3):
                raise TimeoutError("test validation not released")
            return original(data, *args)

        app = create_app(self.database, self.tokens.verifier, resource_limits=resources, connection_policy=policy)
        bob = {"Authorization": "Bearer " + self.tokens.token("bob")}
        with TestClient(app) as client:
            first_id, second_id = self.session(client), self.session(client, bob)
            with client.websocket_connect(f"/api/v2/assist-sessions/{first_id}/stream", headers=self.headers) as first:
                with client.websocket_connect(f"/api/v2/assist-sessions/{second_id}/stream", headers=bob) as second:
                    first_ready, second_ready = first.receive_json(), second.receive_json()
                    try:
                        with patch("eyeguide.entrypoints.api.v2_sessions.validate_jpeg", slow):
                            first.send_json(self.frame(first_ready, JPEG))
                            self.assertTrue(started.wait(2))
                            self.assertEqual(first.receive_json()["error"]["code"], "BUSY")
                            self.assertEqual(app.state.resource_budget.images.active_count, 1)
                            second.send_json(self.frame(second_ready, JPEG))
                            self.assertEqual(second.receive_json()["error"]["code"], "BUSY")
                    finally:
                        release.set()
                    deadline = time.monotonic() + 2
                    while app.state.resource_budget.images.active_count and time.monotonic() < deadline:
                        time.sleep(0.01)
                    self.assertEqual(app.state.resource_budget.images.active_count, 0)
                    second.send_json(self.frame(second_ready, JPEG, 2))
                    self.assertEqual(second.receive_json()["type"], "frame.accepted")
                    self.assertEqual(second.receive_json()["type"], "frame.result")
                    self.stop(first, first_ready, 2)
                    self.stop(second, second_ready, 3)
            record = client.get(f"/api/v2/assist-sessions/{first_id}", headers=self.headers).json()
            self.assertEqual(record["summary"]["frames_received"], 0)

    def test_stopping_inference_keeps_connection_quota_until_completion(self):
        pipeline = BlockingVision()
        manager = SessionManager(lambda: pipeline, SystemClock())
        resources = ResourceLimits(max_connections=1)
        app = create_app(self.database, self.tokens.verifier, manager, resource_limits=resources)
        with TestClient(app) as client:
            first_id, next_id = self.session(client), self.session(client)
            with client.websocket_connect(f"/api/v2/assist-sessions/{first_id}/stream", headers=self.headers) as ws:
                ready = ws.receive_json()
                try:
                    ws.send_json(self.frame(ready, JPEG))
                    self.assertEqual(ws.receive_json()["type"], "frame.accepted")
                    self.assertTrue(pipeline.started.wait(2))
                    stop = client.post(f"/api/v2/assist-sessions/{first_id}/stop", headers=self.headers,
                                       json={"reason": "user_stop"})
                    self.assertEqual(stop.json()["state"], "stopping")
                    with self.assertRaises(WebSocketDenialResponse) as denied:
                        with client.websocket_connect(f"/api/v2/assist-sessions/{next_id}/stream", headers=self.headers):
                            pass
                    self.assertEqual(denied.exception.status_code, 429)
                finally:
                    pipeline.release.set()
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline:
                record = client.get(f"/api/v2/assist-sessions/{first_id}", headers=self.headers).json()
                if record["state"] == "ended":
                    break
                time.sleep(0.01)
            with client.websocket_connect(f"/api/v2/assist-sessions/{next_id}/stream", headers=self.headers) as ws:
                self.assertEqual(self.stop(ws, ws.receive_json(), 1)["state"], "ended")

    def test_user_image_quota_does_not_block_other_user_below_global_limit(self):
        resources = ResourceLimits(max_connections=3, max_user_connections=2,
                                   max_image_validations=2, max_user_image_validations=1)
        started, release = threading.Event(), threading.Event()
        calls, lock = [], threading.Lock()

        def first_blocks(data, *args):
            with lock:
                calls.append(1)
                first = len(calls) == 1
            if first:
                started.set()
                if not release.wait(3):
                    raise TimeoutError("test did not release image check")
            return validate_jpeg(data, *args)

        app = create_app(self.database, self.tokens.verifier, resource_limits=resources)
        bob = {"Authorization": "Bearer " + self.tokens.token("bob")}
        with TestClient(app) as client:
            first_id, second_id, bob_id = self.session(client), self.session(client), self.session(client, bob)
            with client.websocket_connect(f"/api/v2/assist-sessions/{first_id}/stream", headers=self.headers) as first:
                with client.websocket_connect(f"/api/v2/assist-sessions/{second_id}/stream", headers=self.headers) as second:
                    with client.websocket_connect(f"/api/v2/assist-sessions/{bob_id}/stream", headers=bob) as bob_ws:
                        ready, second_ready, bob_ready = first.receive_json(), second.receive_json(), bob_ws.receive_json()
                        try:
                            with patch("eyeguide.entrypoints.api.v2_sessions.validate_jpeg", first_blocks):
                                first.send_json(self.frame(ready, JPEG))
                                self.assertTrue(started.wait(2))
                                second.send_json(self.frame(second_ready, JPEG))
                                self.assertEqual(second.receive_json()["error"]["code"], "BUSY")
                                bob_ws.send_json(self.frame(bob_ready, JPEG))
                                self.assertEqual(bob_ws.receive_json()["type"], "frame.accepted")
                                self.assertEqual(bob_ws.receive_json()["type"], "frame.result")
                        finally:
                            release.set()
                        self.assertEqual(first.receive_json()["type"], "frame.accepted")
                        self.assertEqual(first.receive_json()["type"], "frame.result")
                        second.send_json(self.frame(second_ready, JPEG, 2))
                        self.assertEqual(second.receive_json()["type"], "frame.accepted")
                        self.assertEqual(second.receive_json()["type"], "frame.result")
                        self.stop(first, ready, 2)
                        self.stop(second, second_ready, 3)
                        self.stop(bob_ws, bob_ready, 2)


class ImageValidatorTests(unittest.TestCase):
    def test_small_real_jpeg_is_valid(self):
        validate_jpeg(JPEG, 2, 2, 4, 4, 16)

    def test_actual_dimensions_are_checked_before_pixel_decode(self):
        data = make_image((20, 20))
        with patch.object(Image.Image, "load", side_effect=AssertionError("must not decode oversized image")):
            with self.assertRaises(IdentityError) as caught:
                validate_jpeg(data, 2, 2, 4, 4, 16)
        self.assertEqual(caught.exception.code, "FRAME_TOO_LARGE")

    def test_user_quota_is_atomic_and_double_release_is_safe(self):
        quota = UserQuota(2, 1)
        alice, bob, charlie = uuid4(), uuid4(), uuid4()
        with ThreadPoolExecutor(max_workers=4) as executor:
            tickets = list(executor.map(lambda number: quota.claim(alice), range(4)))
        accepted = [ticket for ticket in tickets if ticket is not None]
        self.assertEqual(len(accepted), 1)
        bob_ticket = quota.claim(bob)
        self.assertIsNotNone(bob_ticket)
        self.assertIsNone(quota.claim(charlie))
        quota.release(accepted[0])
        quota.release(accepted[0])
        self.assertEqual(quota.active_count, 1)
        charlie_ticket = quota.claim(charlie)
        self.assertIsNotNone(charlie_ticket)
        quota.release(bob_ticket)
        quota.release(charlie_ticket)
        self.assertEqual(quota.active_count, 0)


class IncomingMessageTests(unittest.IsolatedAsyncioTestCase):
    async def test_utf8_byte_limit_is_checked_before_json_parse(self):
        class Socket:
            async def receive(self):
                return {"type": "websocket.receive", "text": "中" * 6}

        with patch("eyeguide.entrypoints.api.incoming_message.json.loads", side_effect=AssertionError("must not parse")):
            with self.assertRaises(IncomingMessageError) as caught:
                await read_client_message(Socket(), 16)
        self.assertEqual(caught.exception.close_code, 1009)

    async def test_invalid_json_constants_and_deep_structure_are_rejected(self):
        class Socket:
            def __init__(self, text):
                self.text = text

            async def receive(self):
                return {"type": "websocket.receive", "text": self.text}

        for text in ("{", "NaN", "Infinity", "[" * 1500 + "]" * 1500):
            with self.subTest(text=text[:8]), self.assertRaises(IncomingMessageError) as caught:
                await read_client_message(Socket(text), 10000)
            self.assertEqual(caught.exception.code, "BAD_MESSAGE")
