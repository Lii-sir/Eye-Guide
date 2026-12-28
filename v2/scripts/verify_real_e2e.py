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
    ttl_outcomes = []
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
                    samples = args.source[-1:] if stop_in_flight else args.source * args.repeat
                    for source in samples:
                        encoded_started = time.perf_counter()
                        frames = local_frames(source.resolve(), 1)
                        try:
                            data, width, height = next(frames)
                        finally:
                            frames.close()
                        frame_id = str(uuid4())
                        started = time.perf_counter()
                        await send("sensor.frame", frame_id=frame_id, captured_elapsed_ms=encoded_started * 1000,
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
                            assert message["status"] == "ok" or (args.allow_expired and message["status"] == "expired"), "frame expired or unavailable"
                            assert message["risk"]["status"] in ("observed", "unknown", "expired")
                            assert all(obj["distance_meters"] is None for obj in message["detections"])
                            if message["risk"]["status"] != "observed":
                                assert message["hazard_level"] == "unknown" and message["speech"] is None
                            received = time.perf_counter()
                            client_age = (received - encoded_started) * 1000
                            client_expired = client_age > ready["limits"]["result_ttl_ms"]
                            ttl_outcomes.append(not client_expired and message["status"] == "ok")
                            assert args.allow_expired or not client_expired, "client capture-to-result TTL exceeded"
                            timings = None
                            for _ in range(100):
                                timings = next((row for row in list(app.state.session_manager.frame_timings) if row["frame_id"] == frame_id), None)
                                if timings is not None: break
                                await asyncio.sleep(.01)
                            emit({"event": "result", "sample": source.name, "elapsed_ms": round((received-started)*1000, 2),
                                  "encode_ms": round((started-encoded_started)*1000, 2), "timings": timings,
                                  "capture_to_result_ms": round(client_age, 2),
                                  "client_action": "drop_expired" if client_expired or message["status"] == "expired" else "accept",
                                  "client_speech": bool(not client_expired and message["status"] == "ok" and message["speech"]),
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
            deadline = time.perf_counter() + 20
            while True:
                summary = (await client.get(f"/api/v2/assist-sessions/{session_id}", headers=headers)).json()
                if summary["state"] == "ended":
                    assert summary["end_reason"] == "user_stop"
                    emit({"event": "summary", "state": summary["state"], "counts": summary["summary"]})
                    break
                assert time.perf_counter() < deadline, "session did not finalize"
                await asyncio.sleep(.05)

        pid = app.state.inference_worker.pid
        await run_session(await session())
        await run_session(await session(), stop_in_flight=True)
        assert app.state.inference_worker.pid == pid, "models reloaded across sessions"
        diagnostics = await app.state.diagnostic_snapshot()
        assert diagnostics["sessions"]["active_or_stopping"] == 0
        assert diagnostics["resources"]["connection_claims"] == 0
        assert diagnostics["resources"]["open_streams"] == 0
        assert diagnostics["counters"]["frames_accepted"] == len(ttl_outcomes) + 1
        emit({"event": "diagnostics", "snapshot": diagnostics})
        emit({"event": "passed", "models_reused": True, "late_results": 0,
              "realtime_all_frames_within_ttl": all(ttl_outcomes),
              "expired_frames": sum(not value for value in ttl_outcomes), "frame_count": len(ttl_outcomes)})


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ai-python", type=Path, default=REPOSITORY / "v1/.venv/Scripts/python.exe")
    parser.add_argument("--device", default="cpu")
    parser.add_argument("--depth-max-input-edge", type=int, default=0, help="0 为基线；518 显式限制深度输入长边")
    parser.add_argument("--result-ttl-ms", type=float, default=500)
    parser.add_argument("--repeat", type=int, default=1, help="两张样例短序列重复 1—3 次")
    parser.add_argument("--allow-expired", action="store_true", help="测量模式保留过期失败，不伪报实时通过")
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--source", type=Path, nargs="+", default=[
        REPOSITORY / "v1/.venv/Lib/site-packages/ultralytics/assets/bus.jpg",
        REPOSITORY / "v1/datasets/blind_road_paddleseg/images/val/-_-_71_005_jpeg_jpg.rf.246c07c2774a6810477993017494476e.jpg"])
    args = parser.parse_args()
    if not 1 <= len(args.source) <= 2 or not 0 < args.result_ttl_ms <= 30000 or not 1 <= args.repeat <= 3:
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
                                 ttl_ms=args.result_ttl_ms, depth_max_input_edge=args.depth_max_input_edge) as (app, ca, cert, key):
            listener = socket.socket()
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
            server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False,
                ws="websockets-sansio", ws_max_size=4_194_304, ssl_certfile=str(cert), ssl_keyfile=str(key)))
            thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
            thread.start()
            try:
                deadline = time.perf_counter() + 150
                while not server.started and thread.is_alive() and time.perf_counter() < deadline:
                    time.sleep(.05)
                assert server.started, "real service did not start"
                emit({"event": "server", "transport": "HTTPS/WSS", "device": args.device,
                      "depth_max_input_edge": args.depth_max_input_edge,
                      "startup": app.state.inference_worker.startup_timings,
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
