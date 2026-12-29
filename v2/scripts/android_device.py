"""项目隔离ADB入口：不输出设备序列号/口令，不卸载App或改系统驱动/信任设置。"""

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import urlsplit

PROJECT = Path(__file__).resolve().parents[1]


def main(args):
    from verify_postgres import private_directory
    root = PROJECT/".local/private/android-user"
    if not root.exists(): private_directory(root)
    home = root/".android"; home.mkdir(exist_ok=True)
    env = {**os.environ, "ANDROID_USER_HOME": str(home), "ANDROID_SDK_HOME": str(root), "ANDROID_ADB_LOG_PATH": str(root/"adb.log")}
    # Windows原生ADB仍使用系统用户配置位置维护默认认证密钥；不读取/覆盖/输出该密钥。
    for key in ("ADB_SERVER_SOCKET", "ADB_TRACE", "ADB_VENDOR_KEYS"): env.pop(key, None)
    adb = PROJECT/".local/android-sdk/platform-tools/adb.exe"
    if not adb.is_file(): raise RuntimeError("PROJECT_ADB_MISSING")
    def call(*values, timeout=20):
        result = subprocess.run([str(adb), "-P", "5038", *values], env=env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout, creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        if result.returncode:
            code = re.search(r"Failure \[([A-Z_]+)", result.stdout+result.stderr)
            raise RuntimeError(code[1] if code else "ADB_COMMAND_FAILED")
        return result.stdout
    call("start-server")
    rows = [line.split() for line in call("devices", "-l").splitlines()[1:] if line.strip()]
    if len(rows) != 1 or rows[0][1] != "device":
        print(json.dumps({"device_count": len(rows), "states": [row[1] for row in rows],
            "server_port": 5038, "serials_redacted": True}))
        return 1
    serial = rows[0][0]
    def device(*values, timeout=20): return call("-s", serial, *values, timeout=timeout)
    info = {name: device("shell", "getprop", key).strip() for name, key in (
        ("manufacturer", "ro.product.manufacturer"), ("model", "ro.product.model"),
        ("android", "ro.build.version.release"), ("api", "ro.build.version.sdk"))}
    if args.action != "status" and info["model"] != args.expected_model:
        raise RuntimeError("DEVICE_MODEL_MISMATCH")
    if args.action == "status":
        try: installed = "package:" in device("shell", "pm", "path", "com.eyeguide.android")
        except RuntimeError: installed = False
        print(json.dumps({"authorized": True, "server_port": 5038, "package_install_confirmed": installed, **info}, ensure_ascii=False))
    elif args.action == "install":
        apk = PROJECT/"android/app/build/outputs/apk/debug/app-debug.apk"
        if not apk.is_file(): raise RuntimeError("DEBUG_APK_MISSING")
        aapt = PROJECT/".local/android-sdk/build-tools/34.0.0/aapt.exe"
        package = subprocess.run([str(aapt), "dump", "badging", str(apk)], capture_output=True, text=True, timeout=15)
        if "package: name='com.eyeguide.android'" not in package.stdout: raise RuntimeError("APK_PACKAGE_MISMATCH")
        result = device("install", "-r", str(apk), timeout=90)
        if "Success" not in result: raise RuntimeError("APK_INSTALL_NOT_CONFIRMED")
        print(json.dumps({"installed": True, "package": "com.eyeguide.android", "user_data_preserved": True, **info}))
    elif args.action == "launch":
        device("shell", "am", "start", "-n", "com.eyeguide.android/.MainActivity")
        print(json.dumps({"launch_requested": True, "package": "com.eyeguide.android"}))
    elif args.action == "forward":
        if not args.run_dir: raise RuntimeError("CANDIDATE_RUN_DIR_REQUIRED")
        from candidate import record
        state = record(args.run_dir)
        if state["phase"] != "ready": raise RuntimeError("CANDIDATE_NOT_READY")
        for field in ("api_base", "issuer"):
            number = urlsplit(state[field]).port
            if not number: raise RuntimeError("CANDIDATE_PORT_MISSING")
            device("reverse", "tcp:"+str(number), "tcp:"+str(number))
        from cryptography import x509
        from cryptography.hazmat.primitives.serialization import Encoding
        assets = root/"public-ca"; assets.mkdir(exist_ok=True)
        remote = "/sdcard/Download/EyeGuide-"+state["run_id"][:8]
        device("shell", "mkdir", "-p", remote)
        for field, name in (("api_ca", "api-ca.crt"), ("idp_ca", "idp-ca.crt")):
            # 只重新序列化公开证书，即使误给合并PEM也不会推私钥/身份配置到手机。
            cert = x509.load_pem_x509_certificate(Path(state[field]).read_bytes())
            target = assets/name; target.write_bytes(cert.public_bytes(Encoding.PEM))
            device("push", str(target), remote+"/"+name)
        print(json.dumps({"reverse_ready": True, "api_base": state["api_base"], "issuer": state["issuer"],
            "public_ca_directory_on_phone": remote, "certificate_trust_requires_user": True}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"): sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("status", "install", "forward", "launch"))
    parser.add_argument("--run-dir", type=Path)
    parser.add_argument("--expected-model", default="V2171A", help="变更操作只允许操作者明确选定的型号")
    args = parser.parse_args()
    try: raise SystemExit(main(args))
    except Exception as error:
        # 不回显ADB原始输出/序列号、token或进程参数。
        print(json.dumps({"ok": False, "code": str(error) if isinstance(error, RuntimeError) else type(error).__name__}))
        raise SystemExit(1)
