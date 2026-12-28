"""隔离本机的双用户持续运行/断连重建；固定500ms，不记录凭据或图像。"""

import argparse
import asyncio
import base64
from collections import Counter
from contextlib import AsyncExitStack
import json
import math
import os
from pathlib import Path
import shutil
import socket
import ssl
import subprocess
import sys
import threading
import time
from uuid import uuid4

from run_real_demo import PROJECT, REPOSITORY, attach_ai_environment, service_environment

BOUNDS = (100, 250, 500, 750, 1000, 2000, 5000, 20000)


class Metrics:
    """固定计数/直方图；不保存两小时的逐帧结果或无限ID集合。"""
    def __init__(self):
        self.counts = Counter()
        self.age_count = 0
        self.age_sum = self.age_max = 0.
        self.buckets = [0] * (len(BOUNDS) + 1)
        self.last_covered_window = -1
        self.covered_windows = 0
        self.max_result_gap_s = 0.

    def result(self, age, message, stopping, elapsed):
        self.counts["results"] += 1
        self.age_count += 1
        self.age_sum += age
        self.age_max = max(self.age_max, age)
        self.buckets[next((i for i, upper in enumerate(BOUNDS) if age <= upper), len(BOUNDS))] += 1
        expired = age > 500 or message["status"] == "expired"
        self.counts["server_expired"] += message["status"] == "expired"
        self.counts["client_age_expired"] += age > 500
        self.counts["expired_union"] += expired
        self.counts["unavailable"] += message["status"] == "unavailable"
        timely = message["status"] == "ok" and not expired and not stopping
        self.counts["timely"] += timely
        self.counts["client_stop_suppressed"] += stopping
        self.counts["would_speak"] += bool(timely and message.get("speech"))
        self.counts["observed_risk"] += bool(timely and (message.get("risk") or {}).get("status") == "observed")
        window = int(elapsed / .5)
        if timely and window != self.last_covered_window:
            self.covered_windows += 1
            self.last_covered_window = window

    def summary(self, elapsed):
        cumulative, p95 = 0, None
        for index, count in enumerate(self.buckets):
            cumulative += count
            if self.age_count and cumulative >= math.ceil(.95 * self.age_count):
                p95 = BOUNDS[index] if index < len(BOUNDS) else None
                break
        def ratio(numerator, denominator):
            return round(numerator / denominator, 5) if denominator else None
        return {"counts": dict(self.counts), "result_fps": round(self.counts["results"] / elapsed, 4),
            "timely_fps": round(self.counts["timely"] / elapsed, 4),
            "timely_per_accepted": ratio(self.counts["timely"], self.counts["accepted"]),
            "timely_per_result": ratio(self.counts["timely"], self.counts["results"]),
            "expired_per_result": ratio(self.counts["expired_union"], self.counts["results"]),
            "half_second_window_coverage": ratio(self.covered_windows, math.ceil(elapsed / .5)),
            "age_mean_ms": round(self.age_sum / self.age_count, 3) if self.age_count else None,
            "age_max_ms": round(self.age_max, 3), "age_p95_bucket_upper_ms": p95,
            "age_bucket_counts": dict(zip([str(value) for value in BOUNDS] + ["over_20000"], self.buckets)),
            "max_result_gap_s_excluding_planned_reconnect": round(self.max_result_gap_s, 3)}


class Client:
    def __init__(self, label, metrics, http, headers, base, context, sources, fps, origin, mode):
        self.label, self.metrics, self.http, self.headers = label, metrics, http, headers
        self.base, self.context, self.sources, self.fps = base, context, sources, fps
        self.origin, self.mode = origin, mode
        self.pending = {}
        self.sequence = 0
        self.lock = asyncio.Lock()
        self.running = False
        self.stopping = self.expected_close = False
        self.stop_ack = asyncio.Event()
        self.last_result = None

    async def open(self, device):
        from websockets.asyncio.client import connect
        response = await self.http.post("/api/v2/assist-sessions", headers={**self.headers, "Idempotency-Key": str(uuid4())},
            json={"device_id": device, "protocol_version": "2.0"})
        assert response.status_code == 201, "create failed"
        self.session = response.json()["session_id"]
        self.ws = await connect(self.base.replace("https://", "wss://") + f"/api/v2/assist-sessions/{self.session}/stream",
            ssl=self.context, additional_headers=self.headers, proxy=None, open_timeout=10)
        ready = json.loads(await asyncio.wait_for(self.ws.recv(), 10))
        from eyeguide.contracts.models import ServerMessage
        ServerMessage.model_validate(ready)
        assert ready["type"] == "session.ready" and ready["session_id"] == self.session
        assert ready["limits"]["result_ttl_ms"] == 500, "TTL must remain 500ms"
        assert ready["capabilities"]["backend"] == self.mode
        if self.mode == "real":
            assert all(ready["capabilities"][key] for key in ("obstacles", "depth", "blind_road"))
        self.interval = max(1 / self.fps, 1 / ready["limits"]["upload_fps_limit"]) + .002
        self.envelope = {"protocol_version": "2.0", "session_id": self.session, "connection_id": ready["connection_id"]}
        self.receiver = asyncio.create_task(self.receive(), name=self.label + "-receive")
        self.heartbeat = asyncio.create_task(self.ping(), name=self.label + "-heartbeat")

    async def send(self, kind, **payload):
        async with self.lock:
            self.sequence += 1
            await self.ws.send(json.dumps({**self.envelope, "seq": self.sequence, "type": kind, **payload}))

    async def ping(self):
        while True:
            await asyncio.sleep(2)
            await self.send("ping", nonce=str(uuid4()))

    def start(self):
        self.running = True
        self.producer = asyncio.create_task(self.produce(), name=self.label + "-send")

    async def produce(self):
        from eyeguide.entrypoints.replay_obstacles import local_frames
        index = 0
        def encode(source):
            frames = local_frames(source, 1)
            try:
                return next(frames)
            finally:
                frames.close()
        while self.running:
            captured = time.perf_counter()
            data, width, height = await asyncio.to_thread(encode, self.sources[index % len(self.sources)])
            index += 1
            if not self.running:
                return
            assert len(self.pending) < 64, "client pending bound exceeded"
            frame_id = str(uuid4())
            async with self.lock:
                self.sequence += 1
                self.pending[frame_id] = [captured, self.sequence, False]
                await self.ws.send(json.dumps({**self.envelope, "seq": self.sequence, "type": "sensor.frame",
                    "frame_id": frame_id, "captured_elapsed_ms": captured * 1000, "width": width, "height": height,
                    "image_jpeg_b64": base64.b64encode(data).decode()}))
            self.metrics.counts["sent"] += 1
            self.metrics.counts["jpeg_bytes_sent"] += len(data)
            await asyncio.sleep(max(0, self.interval - (time.perf_counter() - captured)))

    async def receive(self):
        from websockets.exceptions import ConnectionClosed
        from eyeguide.contracts.models import ServerMessage
        try:
            while True:
                message = json.loads(await self.ws.recv())
                ServerMessage.model_validate(message)
                assert (message["session_id"], message["connection_id"]) == (self.session, self.envelope["connection_id"]), "cross-session message"
                kind = message["type"]
                if kind == "pong":
                    self.metrics.counts["pongs"] += 1
                elif kind == "session.stopped":
                    self.stop_ack.set()
                elif kind == "error":
                    self.metrics.counts["error:" + message["error"]["code"]] += 1
                    rejected = next((key for key, frame in self.pending.items() if frame[1] == message["seq"]), None)
                    if rejected:
                        self.pending.pop(rejected)
                elif kind in ("frame.accepted", "frame.dropped", "frame.result"):
                    frame = self.pending.get(message["frame_id"])
                    assert frame is not None and frame[1] == message["seq"], "old or foreign frame result"
                    if kind == "frame.accepted":
                        assert not frame[2], "duplicate accept"
                        frame[2] = True
                        self.metrics.counts["accepted"] += 1
                    else:
                        self.pending.pop(message["frame_id"])
                        if kind == "frame.dropped":
                            self.metrics.counts["latest_replaced"] += 1
                        else:
                            assert frame[2] and not self.stop_ack.is_set(), "result after stop acknowledgement"
                            now = time.perf_counter()
                            if self.last_result is not None:
                                self.metrics.max_result_gap_s = max(self.metrics.max_result_gap_s, now - self.last_result)
                            self.last_result = now
                            if message["status"] != "ok":
                                assert message.get("speech") is None and message["hazard_level"] == "unknown"
                            self.metrics.result((now - frame[0]) * 1000, message, self.stopping, now - self.origin)
        except ConnectionClosed:
            assert self.expected_close or self.stopping, "unexpected disconnection"

    def check(self):
        for task in (self.receiver, self.heartbeat, self.producer):
            if task.done():
                task.result()
                raise AssertionError("active client task exited")

    async def close(self, abort=False):
        self.running = False
        self.stopping = True  # 停止请求前立即禁止旧结果触发模拟播报。
        await asyncio.wait_for(self.producer, 5)
        self.heartbeat.cancel()
        await asyncio.gather(self.heartbeat, return_exceptions=True)
        self.expected_close = True
        started = time.perf_counter()
        if abort:
            self.ws.transport.abort()  # 受控TCP中断，不改网络/系统配置。
        else:
            await self.send("session.stop", reason="user_stop")
            await asyncio.wait_for(self.stop_ack.wait(), 20)
            await self.ws.close()
        await asyncio.wait_for(self.receiver, 20)
        self.metrics.counts["unresolved_on_close"] += len(self.pending)
        self.pending.clear()
        deadline = time.perf_counter() + 20
        while True:
            response = await self.http.get(f"/api/v2/assist-sessions/{self.session}", headers=self.headers)
            body = response.json()
            if body["state"] in ("ended", "interrupted"):
                assert body["end_reason"] == ("connection_lost" if abort else "user_stop")
                return round(time.perf_counter() - started, 3)
            assert time.perf_counter() < deadline, "session finalization timed out"
            await asyncio.sleep(.05)

    async def cleanup(self):
        """连准备阶段断言失败也关闭已开的流；不让测试客户端遗留到停服阶段。"""
        self.running = False
        self.stopping = self.expected_close = True
        tasks = [getattr(self, name, None) for name in ("producer", "heartbeat", "receiver")]
        for task in tasks:
            if task is not None and not task.done():
                task.cancel()
        await asyncio.gather(*(task for task in tasks if task is not None), return_exceptions=True)
        try:
            await asyncio.wait_for(self.ws.close(), 4)
        except Exception:
            self.ws.transport.abort()


def resource_sample(worker_pid, gpu_index, previous):
    sample = {"at_elapsed": time.perf_counter()}
    try:
        import psutil
        sample["host_cpu_percent"] = psutil.cpu_percent()
        sample["logical_cpus"] = psutil.cpu_count()
        sample["host_available_mib"] = round(psutil.virtual_memory().available / 1048576, 1)
        for label, pid in (("parent_api_and_load_generator", os.getpid()), ("worker", worker_pid)):
            if pid is None:
                sample[label + "_status"] = "not_running"
                continue
            process = psutil.Process(pid)
            cpu = process.cpu_times()
            total = cpu.user + cpu.system
            old = previous.get(pid)
            sample[label + "_rss_mib"] = round(process.memory_info().rss / 1048576, 2)
            sample[label + "_cpu_one_core_percent"] = round((total-old[0])/(sample["at_elapsed"]-old[1])*100, 2) if old else None
            previous[pid] = total, sample["at_elapsed"]
    except Exception:
        sample["cpu_memory_status"] = "not_available"
    tool = shutil.which("nvidia-smi")
    if tool:
        try:
            result = subprocess.run([tool, "--id=" + str(gpu_index), "--query-gpu=utilization.gpu,memory.used,memory.total",
                "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=3)
            values = [float(value.strip()) for value in result.stdout.strip().split(",")]
            sample.update(gpu_device_util_percent=values[0], gpu_device_used_mib=values[1], gpu_device_total_mib=values[2])
        except (ValueError, OSError, subprocess.TimeoutExpired):
            sample["gpu_status"] = "not_available"
    return sample


async def verify(args, app, base, context, directory, emit):
    import httpx
    from websockets.asyncio.client import connect
    from websockets.exceptions import InvalidStatus
    metrics = [Metrics(), Metrics()]
    origin = time.perf_counter()
    devices, clients = [], []
    async with httpx.AsyncClient(base_url=base, verify=context, trust_env=False, timeout=10) as http, AsyncExitStack() as cleanup:
        headers = [{"Authorization": "Bearer " + (directory / ("demo-" + letter + ".token")).read_text()} for letter in ("a", "b")]
        for index in range(2):
            response = await http.post("/api/v2/devices", headers=headers[index], json={"installation_id": str(uuid4()),
                "label": "concurrency-fixture", "app_version": "0.2.0"})
            assert response.status_code == 200
            devices.append(response.json()["device_id"])
            client = Client("AB"[index], metrics[index], http, headers[index], base, context,
                            args.source, args.fps, origin, args.mode)
            await client.open(devices[-1]); clients.append(client)
            cleanup.push_async_callback(client.cleanup)
        # 他人不可读/停；第三条合法身份连接也不能越过双连接配额。
        path = f"/api/v2/assist-sessions/{clients[0].session}"
        assert (await http.get(path, headers=headers[1])).status_code == 404
        assert (await http.post(path + "/stop", headers=headers[1], json={"reason": "user_stop"})).status_code == 404
        third = (await http.post("/api/v2/assist-sessions", headers={**headers[0], "Idempotency-Key": str(uuid4())},
            json={"device_id": devices[0], "protocol_version": "2.0"})).json()["session_id"]
        try:
            ws = await connect(base.replace("https://", "wss://") + f"/api/v2/assist-sessions/{third}/stream",
                               ssl=context, additional_headers=headers[0], proxy=None, open_timeout=5)
        except InvalidStatus as error:
            assert error.response.status_code == 429, "unexpected quota denial"
            assert json.loads(error.response.body)["error"]["code"] == "BUSY"
        else:
            await ws.close()
            raise AssertionError("third connection exceeded quota")
        assert (await http.post(f"/api/v2/assist-sessions/{third}/stop", headers=headers[0], json={"reason": "user_stop"})).status_code == 200
        pid = app.state.inference_worker.pid
        for client in clients:
            client.start()
        origin = time.perf_counter()
        for client in clients:
            client.origin = origin
        previous, resource_first, resource_last = {}, None, None
        resource_peaks = {}
        next_sample = next_progress = origin
        next_interrupt = origin + args.interrupt_every
        cycles = 0
        async def pulse():
            nonlocal next_sample, next_progress, resource_first, resource_last
            now = time.perf_counter()
            for client in clients:
                client.check()
            if now >= next_sample:
                sample = await asyncio.to_thread(resource_sample, app.state.inference_worker.pid, args.gpu_index, previous)
                sample["elapsed_s"] = round(now-origin, 2)
                sample.pop("at_elapsed")
                resource_first = resource_first or sample
                resource_last = sample
                for key, value in sample.items():
                    if isinstance(value, (float, int)) and key.endswith(("_mib", "_percent")):
                        resource_peaks[key] = max(resource_peaks.get(key, value), value)
                emit({"event": "resources", **sample})
                next_sample = now + 10
            if now >= next_progress:
                snapshot = await app.state.diagnostic_snapshot()
                emit({"event": "progress", "elapsed_s": round(now-origin, 2),
                      "users": [metric.summary(max(.001, now-origin)) for metric in metrics],
                      "counters": snapshot["counters"], "resources": snapshot["resources"], "worker": snapshot["worker"]})
                next_progress = now + 60
        async def observe(seconds):
            until = time.perf_counter() + seconds
            while time.perf_counter() < until:
                await pulse()
                await asyncio.sleep(min(.25, max(0, until-time.perf_counter())))
        try:
            while time.perf_counter() - origin < args.duration:
                if time.perf_counter() >= next_interrupt:
                    old = clients.pop(0)
                    abort = cycles % 2 == 0
                    peer_before = metrics[1].counts["results"]
                    finished_s = await old.close(abort=abort)
                    await observe(args.gap)
                    assert metrics[1].counts["results"] > peer_before, "peer stopped progressing"
                    replacement = Client("A", metrics[0], http, headers[0], base, context, args.source, args.fps, origin, args.mode)
                    await replacement.open(devices[0]); replacement.start(); clients.insert(0, replacement)
                    cleanup.push_async_callback(replacement.cleanup)
                    assert app.state.inference_worker.pid == pid, "disconnect reloaded shared models"
                    cycles += 1
                    emit({"event": "recovery", "cycle": cycles, "aborted": abort, "finalization_s": finished_s,
                          "peer_results_added": metrics[1].counts["results"]-peer_before, "old_results_seen": 0})
                    next_interrupt += args.interrupt_every
                await observe(min(1, max(0, args.duration-(time.perf_counter()-origin))))
            sustained = time.perf_counter() - origin
            # 即使短测没有进入周期，也执行一次断连/重新建流。
            if not cycles:
                old = clients.pop(0)
                await old.close(abort=True)
                await observe(args.gap)
                replacement = Client("A", metrics[0], http, headers[0], base, context, args.source, args.fps, origin, args.mode)
                await replacement.open(devices[0]); replacement.start(); clients.insert(0, replacement)
                cleanup.push_async_callback(replacement.cleanup)
                cycles += 1
                await observe(args.gap)
            peer_before = metrics[1].counts["results"]
            first = clients.pop(0)
            stopped_s = await first.close()
            await observe(args.gap)
            assert metrics[1].counts["results"] > peer_before, "one user's stop affected peer"
            last = clients.pop()
            await last.close()
            elapsed = time.perf_counter() - origin
            snapshot = await app.state.diagnostic_snapshot()
            assert snapshot["sessions"]["active_or_stopping"] == snapshot["resources"]["connection_claims"] == snapshot["resources"]["open_streams"] == 0
            assert app.state.inference_worker.pid == pid
            results = [metric.counts["results"] for metric in metrics]
            fairness = sum(results)**2 / (2 * sum(value**2 for value in results)) if sum(results) else None
            users = [metric.summary(elapsed) for metric in metrics]
            timing_rows = list(app.state.session_manager.frame_timings)
            timing_keys = ("pipeline_total_ms", "depth_total_ms", "blind_inference_ms", "auxiliary_wall_ms", "depth_join_wait_ms")
            stage_means = {}
            for key in timing_keys:
                values = [row[key] for row in timing_rows if key in row]
                if values:
                    stage_means[key] = round(sum(values)/len(values), 3)
            emit({"event": "completed", "mode": args.mode, "sustained_seconds": round(sustained, 3),
                "total_seconds": round(elapsed, 3), "duration_gate_2h": sustained >= 7200,
                "users": users, "result_count_jain_fairness": fairness,
                "draft_realtime_target_met": all((row["age_p95_bucket_upper_ms"] or math.inf) <= 500 and
                    (row["half_second_window_coverage"] or 0) >= .95 for row in users),
                "cycles": cycles, "stop_s": stopped_s, "models_reused": True, "old_results_seen": 0,
                "resource_first": resource_first, "resource_last": resource_last, "resource_peaks": resource_peaks,
                "stage_sample": {"scope": "last_64_delivered_including_expired", "count": len(timing_rows), "mean_ms": stage_means},
                "diagnostics": snapshot, "scope": "local signed identities, desktop replay, not Android/production IdP/field safety"})
        finally:
            for client in clients:
                try:
                    await client.close(abort=True)
                except Exception:
                    await client.ws.close()


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("real", "fake"), required=True)
    parser.add_argument("--duration", type=float, default=7200)
    parser.add_argument("--interrupt-every", type=float, default=1800)
    parser.add_argument("--gap", type=float, default=3)
    parser.add_argument("--fps", type=float, default=5)
    parser.add_argument("--device", default="cuda:0")
    parser.add_argument("--parallel-auxiliary", action=argparse.BooleanOptionalAction, default=None)
    parser.add_argument("--gpu-index", type=int, default=0)
    parser.add_argument("--depth-max-input-edge", type=int, default=0)
    parser.add_argument("--ai-python", type=Path, default=REPOSITORY / "v1/.venv/Scripts/python.exe")
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--source", type=Path, nargs="+", default=[
        REPOSITORY / "v1/.venv/Lib/site-packages/ultralytics/assets/bus.jpg",
        REPOSITORY / "v1/datasets/blind_road_paddleseg/images/val/-_-_71_005_jpeg_jpg.rf.246c07c2774a6810477993017494476e.jpg"])
    args = parser.parse_args()
    if (not 5 <= args.duration <= 7200 or not 2 <= args.interrupt_every <= 7200 or not 1 <= args.gap <= 10
            or not 0 < args.fps <= 5 or not 1 <= len(args.source) <= 2):
        parser.error("时长5—7200秒、断连周期2—7200秒、间隔1—10秒、单用户FPS(0,5]、最多两样本")
    if args.mode == "real":
        attach_ai_environment(args.ai_python)
    import uvicorn
    from run_fake_demo import demo_environment
    directory = (args.output_dir or PROJECT / ".local/concurrent" / uuid4().hex[:12]).resolve()
    if not directory.is_relative_to((PROJECT / ".local").resolve()) or directory.exists():
        parser.error("输出只能是 V2/.local 下的新目录")
    directory.mkdir(parents=True)
    os.environ["EYEGUIDE_CACHE_DIR"] = str(directory / "cache")
    minutes = max(20, math.ceil((args.duration + 120) / 60) + 5)
    with (directory / "report.jsonl").open("x", encoding="utf-8") as report:
        def emit(value):
            line = json.dumps(value, ensure_ascii=False, allow_nan=False)
            report.write(line + "\n"); report.flush()
            if value["event"] == "progress":
                print(json.dumps({"event": "progress", "elapsed_s": value["elapsed_s"],
                    "users": [row["counts"] for row in value["users"]], "resources": value["resources"]}), flush=True)
            elif value["event"] != "resources":
                print(line, flush=True)
        emit({"event": "configuration", "mode": args.mode, "duration_seconds": args.duration,
              "offered_fps_per_user": args.fps, "result_ttl_ms": 500, "test_identity_minutes": minutes,
              "depth_max_input_edge": args.depth_max_input_edge, "interrupt_every": args.interrupt_every,
              "parallel_auxiliary_requested": args.parallel_auxiliary,
              "device": args.device if args.mode == "real" else "process-fake"})
        environment = service_environment(directory, ai_python=args.ai_python, device=args.device,
            depth_max_input_edge=args.depth_max_input_edge, test_identity_minutes=minutes,
            parallel_auxiliary=args.parallel_auxiliary) if args.mode == "real" else demo_environment(
                directory, process_worker=True, test_identity_minutes=minutes)
        with environment as (app, ca, cert, key):
            listener = socket.socket(); listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
            server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False, ws="websockets-sansio",
                ws_max_size=4_194_304, ssl_certfile=str(cert), ssl_keyfile=str(key)))
            thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
            thread.start()
            try:
                deadline = time.perf_counter() + 150
                while not server.started and thread.is_alive() and time.perf_counter() < deadline:
                    time.sleep(.05)
                assert server.started, "service not ready"
                emit({"event": "ready", "startup": app.state.inference_worker.startup_timings,
                      "model_versions": app.state.inference_worker.model_versions_snapshot(),
                      "base_url": f"https://localhost:{port}"})
                asyncio.run(verify(args, app, f"https://localhost:{port}", ssl.create_default_context(cafile=str(ca)), directory, emit))
            except Exception as error:
                emit({"event": "failed", "error_type": type(error).__name__, "complete": False})
                raise
            finally:
                server.should_exit = True
                thread.join(20); listener.close()
                assert not thread.is_alive() and app.state.inference_worker.pid is None
                emit({"event": "shutdown", "worker_exited": True})


if __name__ == "__main__":
    main()
