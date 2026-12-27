"""本机真实 WebSocket 传输测试；不等同于公网、Android 或生产身份服务验收。"""

import socket
import json
import threading
import time
import unittest

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
import uvicorn
from websockets.exceptions import ConnectionClosed, InvalidStatus
from websockets.sync.client import connect
from eyeguide.entrypoints.api.incoming_message import deny_connection_busy


class TransportLimitTests(unittest.TestCase):
    def test_transport_rejects_oversize_before_delivering_to_asgi(self):
        app = FastAPI()
        delivered = []

        @app.websocket("/busy")
        async def busy(ws: WebSocket):
            await deny_connection_busy(ws)

        @app.websocket("/ws")
        async def receive(ws: WebSocket):
            await ws.accept()
            try:
                text = await ws.receive_text()
                delivered.append(text)
                await ws.send_text("ok")
            except WebSocketDisconnect:
                pass

        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        config = uvicorn.Config(app, ws="websockets-sansio", ws_max_size=1024,
                                lifespan="off", log_level="critical", access_log=False)
        server = uvicorn.Server(config)
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 3
            while not server.started and thread.is_alive() and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertTrue(server.started, "local test server did not start")
            with self.assertRaises(InvalidStatus) as denied:
                with connect(f"ws://127.0.0.1:{port}/busy", open_timeout=2, proxy=None):
                    pass
            self.assertEqual(denied.exception.response.status_code, 429)
            self.assertEqual(json.loads(denied.exception.response.body)["error"]["code"], "BUSY")
            for compression in (None, "deflate"):
                with self.subTest(compression=compression):
                    with connect(f"ws://127.0.0.1:{port}/ws", open_timeout=2, close_timeout=1,
                                 proxy=None, compression=compression) as ws:
                        ws.send("x" * 1025)
                        with self.assertRaises(ConnectionClosed) as caught:
                            ws.recv(timeout=2)
                        self.assertIsNotNone(caught.exception.rcvd)
                        self.assertEqual(caught.exception.rcvd.code, 1009)
            self.assertEqual(delivered, [])
            with connect(f"ws://127.0.0.1:{port}/ws", open_timeout=2, close_timeout=1, proxy=None) as ws:
                ws.send("small")
                self.assertEqual(ws.recv(timeout=2), "ok")
            self.assertEqual(delivered, ["small"])
        finally:
            server.should_exit = True
            thread.join(timeout=3)
            if thread.is_alive():
                server.force_exit = True
                thread.join(timeout=2)
            listener.close()
            self.assertFalse(thread.is_alive(), "local test server did not stop")
