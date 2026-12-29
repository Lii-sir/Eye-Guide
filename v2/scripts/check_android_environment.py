"""Android 交付前诊断；只读检查，不安装 SDK、不接受许可、不修改环境。

从仓库根运行 python v2/scripts/check_android_environment.py --help。
SDK 具备后按输出命令构建；安装 CA/USB 调试授权仍由用户在设备上完成。
"""

import argparse
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys


ANDROID = Path(__file__).resolve().parents[1] / "android"


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sdk", type=Path, help="已有 Android SDK 路径，也读取 ANDROID_HOME/ANDROID_SDK_ROOT")
    parser.add_argument("--java-home", type=Path, help="已有 JDK 路径；推荐 JDK17，不自动安装")
    args = parser.parse_args()
    sdk = args.sdk or os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT")
    local_properties = ANDROID / "local.properties"
    if not sdk and local_properties.is_file():
        for line in local_properties.read_text(encoding="utf-8-sig").splitlines():
            if line.strip().startswith("sdk.dir="):
                sdk = line.strip().split("=", 1)[1].replace("\\:", ":").replace("\\\\", "\\")
                break
    if not sdk:
        # 仅查询常用位置；不递归扫描磁盘，不读取其他应用的凭据配置。
        candidate = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "Android/Sdk"
        if candidate.is_dir():
            sdk = candidate
    sdk = Path(sdk).resolve() if sdk else None
    java_home = args.java_home or os.environ.get("JAVA_HOME")
    java = str(Path(java_home) / "bin" / ("java.exe" if os.name == "nt" else "java")) if java_home else shutil.which("java")
    blocked = []
    report = {"project": str(ANDROID), "sdk": str(sdk) if sdk else None,
              "gradle_wrapper": "8.9", "agp": "8.7.3", "kotlin": "2.0.21"}
    try:
        result = subprocess.run([java, "-version"], capture_output=True, text=True, timeout=10) if java else None
        if result is None or result.returncode:
            raise OSError("java unavailable")
        report["java_version"] = (result.stderr or result.stdout).splitlines()[0]
        found = re.search(r'version "(\d+)', report["java_version"])
        report["java_major"] = int(found[1]) if found else None
        if report["java_major"] not in (17, 21):
            blocked.append("当前工程验收使用完整JDK17/21；不要把身份服务的JDK25用于此Gradle构建")
    except (OSError, subprocess.TimeoutExpired):
        blocked.append("提供可运行的 JDK 路径（推荐17），或设置本终端 JAVA_HOME")
    executable_suffix = ".exe" if os.name == "nt" else ""
    jdk_tools = {name: bool(java and Path(java).with_name(name+executable_suffix).is_file()) for name in ("javac", "jlink")}
    report["jdk_tools"] = jdk_tools
    if not all(jdk_tools.values()): blocked.append("构建需要完整JDK17/21（含javac和jlink），不能仅提供Java运行时")
    required = {"platform_35": "platforms/android-35/android.jar",
                "build_tools_34": "build-tools/34.0.0/" + ("aapt2.exe" if os.name == "nt" else "aapt2"),
                "adb": "platform-tools/" + ("adb.exe" if os.name == "nt" else "adb")}
    tools = {key: bool(sdk and (sdk / path).is_file()) for key, path in required.items()}
    report["sdk_components"] = tools
    if not all(tools.values()):
        blocked.append("用户安装/提供 SDK platform35、Build Tools34.0.0、platform-tools，并确认 SDK 许可")
    caches = ANDROID / ".gradle-local"
    report["gradle_distribution_cached"] = any((caches / "wrapper/dists/gradle-8.9-bin").glob("*/gradle-8.9/bin/gradle*"))
    report["agp_cached"] = (caches / "caches/modules-2/files-2.1/com.android.tools.build/gradle/8.7.3").is_dir()
    # 仅环境检查不启动默认5037服务或创建ADB密钥；设备盘点通过隔离入口显式执行。
    report["devices"] = "not_probed"
    report["device_check_command"] = "python -B v2/scripts/android_device.py status"
    report["blocked"] = blocked
    report["build_ready"] = not blocked
    report["build_command"] = ".\\gradlew.bat :app:testDebugUnitTest :app:assembleDebug --no-daemon --console=plain" if os.name == "nt" else "./gradlew :app:testDebugUnitTest :app:assembleDebug --no-daemon --console=plain"
    report["next"] = "在 v2/android 执行构建命令；依赖可由 Gradle 获取。构建成功也不代表真机验收。"
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 2 if blocked else 0


if __name__ == "__main__":
    raise SystemExit(main())
