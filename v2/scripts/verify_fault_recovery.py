"""隔离的真实三模型故障演练；私有父子IPC注入故障，不开放HTTP故障接口。"""

import argparse
import asyncio
import base64
from dataclasses import dataclass
from datetime import datetime
import json
import multiprocessing
import os
from pathlib import Path
import socket
import sqlite3
import ssl
import sys
import time
from uuid import uuid4

from run_real_demo import PROJECT, REPOSITORY, attach_ai_environment, service_environment


@dataclass
class FaultFactory:
    factory: object
    directory: str

    def __call__(self):
        return GatedRealPipeline(self.factory(), Path(self.directory))


class GatedRealPipeline:
    """真实模型算完后可受控挂起结果交付；不是伪造检测或真实GPU挂死。"""
    def __init__(self, pipeline, directory):
        self.pipeline, self.directory = pipeline, directory

    def __getattr__(self, name):
        return getattr(self.pipeline, name)

    def analyze(self, data):
        result = self.pipeline.analyze(data)
        if (self.directory / "hold").exists():
            (self.directory / "entered").touch()
            deadline = time.monotonic()+30
            while (self.directory / "hold").exists():
                if time.monotonic() > deadline:
                    raise TimeoutError("controlled result gate")
                time.sleep(.02)
        return result


def service_process(pipe, directory, ai_python, device, inference_timeout):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"): stream.reconfigure(encoding="utf-8")
    # 只在本演练子进程配置，不改调用者/生产配置或系统环境。
    os.environ.update(EYEGUIDE_INSTANCE_LEASE_SECONDS="6", EYEGUIDE_INSTANCE_RENEW_SECONDS="1",
        EYEGUIDE_WORKER_MAX_RESTARTS="1", EYEGUIDE_WORKER_CHECK_INTERVAL_SECONDS=".2",
        EYEGUIDE_INFERENCE_TIMEOUT_SECONDS=str(inference_timeout), EYEGUIDE_NAVIGATION_PROVIDER="disabled")
    directory = Path(directory)
    import uvicorn
    with service_environment(directory, ai_python=Path(ai_python), device=device, depth_max_input_edge=518) as (app, ca, cert, key):
        worker = app.state.inference_worker
        worker._factory = FaultFactory(worker._factory, str(directory))
        listener = socket.socket(); listener.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False,
            ws="websockets-sansio", ssl_certfile=str(cert), ssl_keyfile=str(key)))

        async def run():
            serving = asyncio.create_task(server.serve(sockets=[listener]))
            pipe.send({"port": listener.getsockname()[1]})
            try:
                while True:
                    command = await asyncio.to_thread(pipe.recv)
                    if command == "snapshot":
                        pipe.send({"started": server.started, "worker_pid": worker.pid,
                            "instance": str(app.state.runtime_instance.instance_id), "startup": worker.startup_timings,
                            "snapshot": await app.state.diagnostic_snapshot()})
                    elif command == "kill_worker":
                        assert worker._process is not None and worker._process.is_alive()
                        worker._process.terminate()  # 仅本子进程直接拥有的multiprocessing句柄。
                        pipe.send({"injected": "owned_worker_exit"})
                    elif command == "crash_service":
                        pipe.send({"injected": "owned_service_exit"})
                        os._exit(73)  # 故意跳过lifespan，留下真实租约/active或stopping记录。
                    elif command == "stop":
                        server.should_exit = True
                        pipe.send({"stopping": True})
                        break
                    else:
                        raise ValueError("unknown control")
                await asyncio.wait_for(serving, 15)
            finally:
                server.should_exit = True
                if not serving.done():
                    await asyncio.wait_for(serving, 15)
                listener.close()
        try:
            asyncio.run(run())
        finally:
            pipe.close()


class Host:
    def __init__(self, directory, args, inference_timeout):
        import psutil
        self.psutil, self.directory, self.workers = psutil, directory, {}
        context = multiprocessing.get_context("spawn")
        self.pipe, child = context.Pipe()
        self.process = context.Process(target=service_process,
            args=(child, str(directory), str(args.ai_python), args.device, inference_timeout))
        self.process.start(); child.close()
        try:
            assert self.pipe.poll(30), "service boot control timed out"
            self.base = "https://localhost:"+str(self.pipe.recv()["port"])
        except BaseException:
            if self.process.is_alive(): self.process.terminate()
            self.process.join(5); self.pipe.close()
            raise

    def command(self, command):
        self.pipe.send(command)
        assert self.pipe.poll(15), "service control timed out"
        result = self.pipe.recv()
        if command == "snapshot" and result["worker_pid"] and result["worker_pid"] not in self.workers:
            try:
                process = self.psutil.Process(result["worker_pid"])
                assert process.ppid() == self.process.pid, "refuse unrelated process"
                self.workers[process.pid] = process
            except self.psutil.NoSuchProcess:
                pass
        return result

    async def snapshot(self):
        return await asyncio.to_thread(self.command, "snapshot")

    async def ready(self):
        deadline = time.monotonic()+150
        states = set()
        while time.monotonic() < deadline:
            result = await self.snapshot()
            states.add(result["snapshot"]["worker"]["state"])
            if result["started"] and result["snapshot"]["worker"]["ready"]:
                return result, sorted(states)
            if result["snapshot"]["worker"]["state"] in ("startup_failed", "startup_timeout", "models_unavailable",
                                                          "restart_exhausted", "termination_failed", "closed"):
                raise AssertionError("worker terminal unavailable: "+result["snapshot"]["worker"]["state"])
            await asyncio.sleep(.1)
        raise AssertionError("real service never became ready")

    def alive(self, process):
        try:
            return process.is_running() and process.status() != self.psutil.STATUS_ZOMBIE
        except self.psutil.NoSuchProcess:
            return False

    async def workers_exit(self, timeout=4):
        deadline = time.monotonic()+timeout
        while time.monotonic() < deadline:
            if not any(self.alive(process) for process in self.workers.values()):
                return True
            await asyncio.sleep(.05)
        return False

    def cleanup(self):
        if self.process.is_alive():
            try:
                self.command("stop"); self.process.join(20)
            except (EOFError, OSError, AssertionError):
                pass
        if self.process.is_alive():
            self.process.terminate(); self.process.join(5)
        # 清理只使用先前校验过ppid、持有创建时间的psutil对象，不按名称扫杀进程。
        forced = 0
        for process in self.workers.values():
            if self.alive(process):
                process.kill(); process.wait(5); forced += 1
        self.pipe.close()
        return forced


class Stream:
    async def open(self, http, headers, host, context, device):
        from websockets.asyncio.client import connect
        response = await http.post("/api/v2/assist-sessions", headers={**headers, "Idempotency-Key": str(uuid4())},
            json={"device_id": device, "protocol_version": "2.0"})
        assert response.status_code == 201
        self.session, self.sequence = response.json()["session_id"], 0
        self.ws = await connect(host.base.replace("https://", "wss://")+f"/api/v2/assist-sessions/{self.session}/stream",
            ssl=context, additional_headers=headers, proxy=None)
        ready = await self.receive()
        assert ready["type"] == "session.ready" and ready["limits"]["result_ttl_ms"] == 500
        assert all(ready["capabilities"][key] for key in ("obstacles", "depth", "blind_road"))
        self.envelope = {"protocol_version": "2.0", "session_id": self.session, "connection_id": ready["connection_id"]}
        return self

    async def receive(self, timeout=15):
        from eyeguide.contracts.models import ServerMessage
        message = json.loads(await asyncio.wait_for(self.ws.recv(), timeout))
        ServerMessage.model_validate(message)
        if hasattr(self, "envelope"):
            assert message["session_id"] == self.session and message["connection_id"] == self.envelope["connection_id"]
        return message

    async def frame(self, sample):
        from eyeguide.entrypoints.replay_obstacles import local_frames
        frames = local_frames(sample, 1)
        try: data, width, height = next(frames)
        finally: frames.close()
        self.sequence += 1; self.frame_id = str(uuid4()); self.captured = time.monotonic()
        await self.ws.send(json.dumps({**self.envelope, "type": "sensor.frame", "seq": self.sequence,
            "frame_id": self.frame_id, "captured_elapsed_ms": self.captured*1000, "width": width, "height": height,
            "image_jpeg_b64": base64.b64encode(data).decode()}))
        accepted = await self.receive()
        assert accepted["type"] == "frame.accepted" and accepted["frame_id"] == self.frame_id


def headers(directory, label="a"):
    return {"Authorization": "Bearer "+(directory/f"demo-{label}.token").read_text(encoding="utf-8").strip()}


async def device(http, auth):
    response = await http.post("/api/v2/devices", headers=auth, json={"installation_id": str(uuid4()),
        "label": "isolated-fault-drill", "app_version": "test"})
    assert response.status_code == 200
    return response.json()["device_id"]


async def entered(directory):
    deadline = time.monotonic()+8
    while not (directory/"entered").exists():
        assert time.monotonic() < deadline, "real model never entered result gate"
        await asyncio.sleep(.02)


async def normal_session(http, auth, host, context, device_id, sample):
    from websockets.exceptions import ConnectionClosed
    stream = await Stream().open(http, auth, host, context, device_id)
    outcomes = []
    try:
        for _ in range(2):
            await stream.frame(sample)
            result = await stream.receive()
            assert result["type"] == "frame.result" and result["frame_id"] == stream.frame_id
            assert result["status"] in ("ok", "expired")  # 500ms过期仍须明确记录，不放宽。
            age = (time.monotonic()-stream.captured)*1000
            timely = result["status"] == "ok" and age <= 500
            if not timely:
                assert result["status"] == "ok" or result.get("speech") is None
            outcomes.append({"status": result["status"], "client_age_ms": round(age, 2), "timely": timely})
            if timely: break
        response = await http.post(f"/api/v2/assist-sessions/{stream.session}/stop", headers=auth, json={"reason": "user_stop"})
        assert response.status_code == 200
        try:
            while True:
                result = await stream.receive()
                assert result["type"] != "frame.result", "late result after stop"
        except ConnectionClosed:
            pass
    finally:
        await stream.ws.close()
    return outcomes


def rows(directory):
    with sqlite3.connect((directory/"demo.sqlite3").resolve().as_uri()+"?mode=ro", uri=True) as connection:
        return connection.execute("SELECT state,end_reason,frames_received,frames_processed,frames_dropped FROM assist_sessions ORDER BY id").fetchall()


def check_recovery_deadlines(directory):
    with sqlite3.connect((directory/"demo.sqlite3").resolve().as_uri()+"?mode=ro", uri=True) as connection:
        values = connection.execute("""SELECT r.lease_expires_at,s.ended_at,r.state FROM runtime_instances r
            JOIN assist_sessions s ON s.runtime_instance_id=r.id WHERE s.end_reason='process_restart'""").fetchall()
    assert len(values) == 2 and all(state == "expired" and datetime.fromisoformat(ended) >= datetime.fromisoformat(expires)
                                  for expires, ended, state in values), "session recovered before owner lease expiry"
    return True


async def exercise(args, directory, scenario, emit):
    import httpx
    from websockets.exceptions import ConnectionClosed
    host = Host(directory, args, 5 if scenario == "worker" else 30)
    streams = []
    completed = False
    try:
        initial, states = await host.ready()
        emit({"event": "ready", "scenario": scenario, "startup_states": states, "startup": initial["startup"]})
        context = ssl.create_default_context(cafile=str(directory/"ca.crt"))
        async with httpx.AsyncClient(base_url=host.base, verify=context, trust_env=False, timeout=15) as http:
            auth = headers(directory); d = await device(http, auth)
            first = await Stream().open(http, auth, host, context, d); streams.append(first)
            if scenario == "service":
                second = await Stream().open(http, headers(directory, "b"), host, context, await device(http, headers(directory, "b")))
                streams.append(second)
            (directory/"hold").touch()
            await first.frame(args.source)
            await entered(directory)  # 真实三模型已算完，控制门仅阻止结果交付。
            if scenario == "worker":
                started = time.monotonic()
                await asyncio.to_thread(host.command, "kill_worker")
                notification = await first.receive(5)
                assert notification["type"] == "error" and notification["error"]["code"] == "MODEL_UNAVAILABLE"
                assert notification["error"]["retryable"]
                notified_ms = (time.monotonic()-started)*1000
                assert (await http.get("/readyz")).status_code == 503
                (directory/"hold").unlink()
                restored, states = await host.ready()
                assert restored["snapshot"]["worker"]["restarts"] == 1
                assert restored["worker_pid"] != initial["worker_pid"]
                try:
                    while True:
                        message = await first.receive()
                        assert message["type"] != "frame.result", "old result escaped worker failure"
                except ConnectionClosed:
                    pass
                outcomes = await normal_session(http, auth, host, context, d, args.source)
                emit({"event": "worker_recovered", "notification_ms": round(notified_ms, 2), "states": states,
                    "startup": restored["startup"], "outcomes": outcomes, "old_results": 0})
                # 用完唯一恢复预算后再退出，验证保持不可用，不无限重载模型。
                await asyncio.to_thread(host.command, "kill_worker")
                await asyncio.sleep(1.5)
                final = await host.snapshot()
                assert final["snapshot"]["worker"]["state"] == "restart_exhausted"
                assert final["snapshot"]["worker"]["restarts"] == 1 and final["worker_pid"] is None
                assert (await http.get("/readyz")).status_code == 503
                emit({"event": "restart_budget_exhausted", "snapshot": final["snapshot"]})
            else:
                response = await http.post(f"/api/v2/assist-sessions/{first.session}/stop", headers=auth, json={"reason": "user_stop"})
                assert response.status_code == 200 and response.json()["state"] == "stopping"
                before = rows(directory)
                assert sorted(row[0] for row in before) == ["active", "stopping"]
                await asyncio.to_thread(host.command, "crash_service")
                await asyncio.to_thread(host.process.join, 5)
                assert host.process.exitcode == 73
                # 模拟整服务异常退出：旧租约未过期时，状态不可直接改为已回收。
                assert rows(directory) == before
                orphan_exited = await host.workers_exit()
                emit({"event": "service_crashed", "orphan_exited": orphan_exited, "states_before_recovery": [r[0] for r in before]})
                assert orphan_exited, "owned worker survived service death"
                (directory/"hold").unlink()
        if scenario == "service":
            host.cleanup()
            host = Host(directory, args, 30)
            restored, states = await host.ready()
            assert restored["instance"] != initial["instance"]
            deadline = time.monotonic()+10
            while any(row[0] != "interrupted" for row in rows(directory)):
                assert time.monotonic() < deadline
                await asyncio.sleep(.1)
            recovered = rows(directory)
            assert all(row[1] == "process_restart" for row in recovered)
            assert [row[2:] for row in recovered] == [row[2:] for row in before]
            context = ssl.create_default_context(cafile=str(directory/"ca.crt"))
            async with httpx.AsyncClient(base_url=host.base, verify=context, trust_env=False, timeout=15) as http:
                auth = headers(directory)
                old = await http.get(f"/api/v2/assist-sessions/{first.session}", headers=auth)
                assert old.status_code == 200 and old.json()["state"] == "interrupted"
                outcomes = await normal_session(http, auth, host, context, d, args.source)
                emit({"event": "service_recovered", "states": states, "startup": restored["startup"],
                    "old_session_states": [row[:2] for row in recovered], "summary_preserved": True,
                    "recovery_not_before_lease_expiry": check_recovery_deadlines(directory), "outcomes": outcomes})
        final = await host.snapshot()
        assert final["snapshot"]["sessions"]["active_or_stopping"] == 0
        assert final["snapshot"]["resources"]["connection_claims"] == 0
        assert final["snapshot"]["finalizers"]["pending"] == 0
        emit({"event": "clean", "scenario": scenario, "snapshot": final["snapshot"], "sqlite_rows": rows(directory)})
        completed = True
    finally:
        for stream in streams:
            await stream.ws.close()
        forced = await asyncio.to_thread(host.cleanup)
        emit({"event": "shutdown", "scenario": scenario, "forced_owned_worker_cleanup": forced,
              "service_exitcode": host.process.exitcode})
        if completed:
            assert forced == 0 and host.process.exitcode == 0, "service/worker cleanup incomplete"


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"): stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ai-python", type=Path, default=REPOSITORY/"v1/.venv/Scripts/python.exe")
    parser.add_argument("--device", default="cuda:0")
    parser.add_argument("--scenario", choices=("all", "worker", "service"), default="all")
    parser.add_argument("--source", type=Path, default=REPOSITORY/"v1/.venv/Lib/site-packages/ultralytics/assets/bus.jpg")
    parser.add_argument("--output-dir", type=Path)
    args = parser.parse_args()
    attach_ai_environment(args.ai_python)
    directory = (args.output_dir or PROJECT/".local/fault-recovery"/uuid4().hex[:10]).resolve()
    if not directory.is_relative_to((PROJECT/".local").resolve()) or directory.exists():
        parser.error("输出必须是v2/.local下的新目录")
    directory.mkdir(parents=True)
    with (directory/"report.jsonl").open("x", encoding="utf-8") as report:
        def emit(value):
            line = json.dumps(value, ensure_ascii=False, allow_nan=False)
            print(line, flush=True); report.write(line+"\n"); report.flush()
        async def run():
            try:
                emit({"event": "configuration", "result_ttl_ms": 500, "instance_lease_seconds": 6,
                    "instance_renew_seconds": 1, "restart_budget": 1, "worker_inference_timeout_seconds": 5,
                    "service_inference_timeout_seconds": 30, "depth_max_input_edge": 518,
                    "device": args.device, "gate": "after_real_inference_before_delivery",
                    "age_scope": "encoded_sample_to_result_not_mobile_capture"})
                for scenario in ("worker", "service") if args.scenario == "all" else (args.scenario,):
                    await exercise(args, directory/scenario, scenario, emit)
                emit({"event": "passed", "scope": "real desktop models, controlled gate, SQLite, signed test identity; not Android/PG/IdP/field safety"})
            except Exception as error:
                emit({"event": "failed", "error_type": type(error).__name__})
                raise
        asyncio.run(run())


if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()
