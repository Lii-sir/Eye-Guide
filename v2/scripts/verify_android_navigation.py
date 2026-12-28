"""共享原生Kotlin控制器的HTTPS Demo验收；无SDK也可跑，不代替APK/真机验证。"""

import argparse
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import threading
import time
from uuid import uuid4

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "src"))
sys.dont_write_bytecode = True
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--java-home", type=Path, help="已有JDK17+，不安装或修改系统JDK")
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--all-core-tests", action="store_true", help="同时执行定位/网络/语音4个受控测试")
    args = parser.parse_args()
    directory = (args.output_dir or PROJECT / ".local/android-navigation-demo" / uuid4().hex[:8]).resolve()
    if not directory.is_relative_to((PROJECT / ".local").resolve()) or directory.exists():
        parser.error("输出必须是v2/.local下的新目录")
    java_home = args.java_home or os.environ.get("JAVA_HOME")
    if java_home:
        if not (Path(java_home) / "bin" / ("java.exe" if os.name == "nt" else "java")).is_file():
            parser.error("JDK路径不可用")
    elif not shutil.which("java"):
        parser.error("指定已有JDK17+的--java-home，不进行全局安装")
    import uvicorn
    from run_fake_demo import demo_environment
    from eyeguide.adapters.amap_walking import DemoWalking
    from eyeguide.adapters.fake import SystemClock
    from eyeguide.application.navigation_service import NavigationService
    navigation = NavigationService(DemoWalking(), SystemClock())
    with demo_environment(directory, navigation_service=navigation) as (app, ca, cert, key):
        listener = socket.socket(); listener.bind(("127.0.0.1", 0)); port = listener.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False, ws="websockets-sansio",
            ssl_certfile=str(cert), ssl_keyfile=str(key)))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = time.perf_counter()+15
            while not server.started and time.perf_counter() < deadline:
                time.sleep(.02)
            if not server.started:
                raise RuntimeError("demo startup failed")
            environment = {**os.environ, "GRADLE_USER_HOME": str(PROJECT / "android/.gradle-local"),
                "EYEGUIDE_NAV_DEMO_BASE_URL": f"https://localhost:{port}", "EYEGUIDE_NAV_DEMO_CA": str(ca),
                "EYEGUIDE_NAV_DEMO_TOKEN_FILE": str(directory / "demo-a.token")}
            if java_home:
                environment["JAVA_HOME"] = str(Path(java_home).resolve())
            command = ["cmd", "/c", "gradlew.bat"] if os.name == "nt" else ["./gradlew"]
            command += ["-p", "core-check", "test"]
            if not args.all_core_tests:
                command += ["--tests", "*NavigationDemoIntegrationTest"]
            command += ["--no-daemon", "--console=plain"]
            result = subprocess.run(command, cwd=PROJECT / "android", env=environment, capture_output=True,
                                    text=True, encoding="utf-8", errors="replace", timeout=180)
            token = (directory / "demo-a.token").read_text(encoding="utf-8").strip()
            output = (result.stdout + result.stderr).replace(token, "[REDACTED]")
            (directory / "gradle-result.txt").write_text(output, encoding="utf-8")
            if result.returncode != 0:
                print(f"Demo验收未通过，请检查本机报告：{directory / 'gradle-result.txt'}")
                return 1
            if navigation._slots.active_count:
                raise RuntimeError("navigation quota not released")
        finally:
            server.should_exit = True; thread.join(12); listener.close()
            if thread.is_alive():
                raise RuntimeError("demo shutdown incomplete")
    print(f"PASS: 共享Kotlin控制器/HTTPS Demo闭环，本机产物：{directory}")
    print("未读取个人定位、未调用真实高德、未生成或验收APK。")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:
        print(f"验收未完成（{type(error).__name__}），请检查项目工具链；未输出凭据或内部异常。")
        raise SystemExit(1)
