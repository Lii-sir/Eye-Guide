"""复用公开发行物校验器，准备含jlink的完整项目JDK21；不修改系统Java。"""

import json
from prepare_oidc import PACKAGES, PROJECT, prepare

PACKAGES["android-jdk"] = {
    "version": "21.0.13.1+2",
    "url": "https://github.com/adoptium/temurin21-binaries/releases/download/jdk-21.0.13.1%2B2/OpenJDK21U-jdk_x64_windows_hotspot_21.0.13.1_2.zip",
    "sha256": "bbebea1469996b276683c9299c227b294f85c847039c82633218186a4ad4fbf2",
    "size": 205447663,
    "evidence": "https://github.com/adoptium/temurin21-binaries/releases/download/jdk-21.0.13.1%2B2/OpenJDK21U-jdk_x64_windows_hotspot_21.0.13.1_2.zip.sha256.txt",
    "license": "GPL-2.0-with-classpath-exception",
}

if __name__ == "__main__":
    print(json.dumps(prepare("android-jdk", directory=PROJECT/".local/android-jdk/21.0.13.1_2")))
