"""启动本机真实 HTTPS/WSS 服务并验收两个固定样例与停止边界，不打印凭据。"""

import argparse
import asyncio
import base64
import json
from pathlib import Path
import socket
import ssl
import sys
import threading
import time
from uuid import uuid4

from run_real_demo import PROJECT, REPOSITORY, attach_ai_environment, service_environment


async def verify(args, app, base, ssl_context, directory, emit):
    import httpx
    from websockets.asyncio.client import connect
    from websockets.exceptions import ConnectionClosed
    from eyeguide.contracts.models import ServerMessage
    from eyeguide.entrypoints.replay_obstacles import local_frames

    token = (directory / "demo-a.token").read_text(encoding="utf-8")
    headers = {"Authorization": "Bearer " + token}
    async with httpx.AsyncClient(base_url=base, verify=ssl_context, trust_env=False, timeout=30) as client:
        assert (await client.get("/api/v2/me")).status_code == 401
        me = await client.get("/api/v2/me", headers=headers)
        assert me.status_code == 200
        emit({"event": "authenticated", "mode": "local-signed-test-identity"})
        device = (await client.post("/api/v2/devices", headers=headers, json={
            "installation_id": str(uuid4()), "label": "real-e2e", "app_version": "0.2.0"})).json()["device_id"]

        async def session():
            response = await client.post("/api/v2/assist-sessions", headers={**headers, "Idempotency-Key": str(uuid4())},
                                         json={"device_id": device, "protocol_version": "2.0"})
            assert response.status_code == 201
            return response.json()["session_id"]

        async def run_session(session_id, *, stop_in_flight=False):
            uri = base.replace("https://", "wss://") + f"/api/v2/assist-sessions/{session_id}/stream"
            async with connect(uri, ssl=ssl_context, additional_headers=headers, proxy=None, open_timeout=10) as ws:
                ready = json.loads(await asyncio.wait_for(ws.recv(), 10))
                ServerMessage.model_validate(ready)
                assert ready["capabilities"] == {"backend": "real", "obstacles": True, "depth": True, "blind_road": True}
                envelope = {"protocol_version": "2.0", "session_id": session_id, "connection_id": ready["connection_id"]}
                send_lock = asyncio.Lock()
                sequence = 0

                async def send(kind, **payload):
                    nonlocal sequence
                    async with send_lock:
                        sequence += 1
                        await ws.send(json.dumps({**envelope, "seq": sequence, "type": kind, **payload}))

                async def heartbeats():
                    while True:
                        await asyncio.sleep(2)
                        await send("ping", nonce=str(uuid4()))

                ping_task = asyncio.create_task(heartbeats())
                try:
                    samples = args.source[-1:] if stop_in_flight else args.source
                    for source in samples:
                        frames = local_frames(source.resolve(), 1)
                        try:
                            data, width, height = next(frames)
                        finally:
                            frames.close()
                        frame_id = str(uuid4())
                        started = time.monotonic()
                        await send("sensor.frame", frame_id=frame_id, captured_elapsed_ms=started * 1000,
                                   width=width, height=height, image_jpeg_b64=base64.b64encode(data).decode())
                        accepted = False
                        while True:
                            message = json.loads(await asyncio.wait_for(ws.recv(), 45))
                            ServerMessage.model_validate(message)
                            if message["type"] == "pong":
                                continue
                            if message["type"] == "frame.accepted":
                                assert message["frame_id"] == frame_id
                                accepted = True
                                if stop_in_flight:
                                    response = await client.post(f"/api/v2/assist-sessions/{session_id}/stop",
                                        headers=headers, json={"reason": "user_stop"})
                                    assert response.status_code == 200
                                    emit({"event": "stop_requested", "state": response.json()["state"]})
                                continue
                            assert message["type"] == "frame.result", message.get("type")
                            assert not stop_in_flight, "late frame result after stop"
                            assert accepted and message["frame_id"] == frame_id
                            assert message["status"] == "ok", "functional frame expired or unavailable"
                            assert message["risk"]["status"] in ("observed", "unknown")
                            assert all(obj["distance_meters"] is None for obj in message["detections"])
                            if message["risk"]["status"] == "observed":
                                assert message["speech"] is not None
                            else:
                                assert message["hazard_level"] == "unknown" and message["speech"] is None
                            emit({"event": "result", "sample": source.name, "elapsed_ms": round((time.monotonic()-started)*1000, 2),
                                  "message": message})
                            break
                    if not stop_in_flight:
                        await send("session.stop", reason="user_stop")
                        while True:
                            message = json.loads(await asyncio.wait_for(ws.recv(), 10))
                            if message["type"] == "pong":
                                continue
                            assert message["type"] == "session.stopped"
                            break
                        try:
                            while True:
                                message = json.loads(await asyncio.wait_for(ws.recv(), 10))
                                assert message["type"] != "frame.result"
                        except ConnectionClosed:
                            pass
                except ConnectionClosed:
                    assert stop_in_flight and accepted
                    emit({"event": "stopped_stream", "late_results": 0})
                finally:
                    ping_task.cancel()
                    await asyncio.gather(ping_task, return_exceptions=True)
            deadline = time.monotonic() + 20
            while True:
                summary = (await client.get(f"/api/v2/assist-sessions/{session_id}", headers=headers)).json()
                if summary["state"] == "ended":
                    assert summary["end_reason"] == "user_stop"
                    emit({"event": "summary", "state": summary["state"], "counts": summary["summary"]})
                    break
                assert time.monotonic() < deadline, "session did not finalize"
                await asyncio.sleep(.05)

        pid = app.state.inference_worker.pid
        await run_session(await session())
        await run_session(await session(), stop_in_flight=True)
        assert app.state.inference_worker.pid == pid, "models reloaded across sessions"
        emit({"event": "passed", "models_reused": True, "late_results": 0})


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ai-python", type=Path, default=REPOSITORY / "v1/.venv/Scripts/python.exe")
    parser.add_argument("--device", default="cpu")
    parser.add_argument("--result-ttl-ms", type=float, default=500)
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--source", type=Path, nargs="+", default=[
        REPOSITORY / "v1/.venv/Lib/site-packages/ultralytics/assets/bus.jpg",
        REPOSITORY / "v1/datasets/blind_road_paddleseg/images/val/-_-_71_005_jpeg_jpg.rf.246c07c2774a6810477993017494476e.jpg"])
    args = parser.parse_args()
    if not 1 <= len(args.source) <= 2 or not 0 < args.result_ttl_ms <= 30000:
        parser.error("最多两张本地样例，TTL 需在 0—30000ms 内")
    attach_ai_environment(args.ai_python)
    import uvicorn
    directory = (args.output_dir or PROJECT / ".local/real-e2e" / uuid4().hex[:12]).resolve()
    if not directory.is_relative_to((PROJECT / ".local").resolve()) or directory.exists():
        parser.error("输出应为 V2/.local 下的新目录")
    directory.mkdir(parents=True)
    with (directory / "report.jsonl").open("x", encoding="utf-8") as report:
        def emit(value):
            line = json.dumps(value, ensure_ascii=False, allow_nan=False)
            print(line, flush=True); report.write(line+"\n"); report.flush()
        with service_environment(directory, ai_python=args.ai_python, device=args.device,
                                 ttl_ms=args.result_ttl_ms) as (app, ca, cert, key):
            listener = socket.socket()
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
            server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False,
                ws="websockets-sansio", ws_max_size=4_194_304, ssl_certfile=str(cert), ssl_keyfile=str(key)))
            thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
            thread.start()
            try:
                deadline = time.monotonic() + 150
                while not server.started and thread.is_alive() and time.monotonic() < deadline:
                    time.sleep(.05)
                assert server.started, "real service did not start"
                emit({"event": "server", "transport": "HTTPS/WSS", "device": args.device,
                      "result_ttl_ms": args.result_ttl_ms, "functional_profile": args.result_ttl_ms != 500})
                context = ssl.create_default_context(cafile=str(ca))
                asyncio.run(verify(args, app, f"https://localhost:{port}", context, directory, emit))
            finally:
                server.should_exit = True
                thread.join(15)
                listener.close()
                assert not thread.is_alive(), "service shutdown did not complete"
                assert app.state.inference_worker.pid is None
                emit({"event": "shutdown", "worker_exited": True})


if __name__ == "__main__":
    main()
