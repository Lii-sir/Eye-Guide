"""项目内固定Keycloak/OpenJDK公开发布物；核对摘要/来源，不安装系统Java或启动服务。"""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import ssl
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, ProxyHandler, Request, build_opener
import zipfile

PROJECT = Path(__file__).resolve().parents[1]
PACKAGES = {
    "keycloak": {"version": "26.8.4",
        "url": "https://github.com/keycloak/keycloak/releases/download/26.8.4/keycloak-26.8.4.zip",
        "sha256": "4e9aad1a4beed29335f2b4e0880cbf63409c9e87ec99ae2de89a44870e88b1d0", "size": 174090487,
        "evidence": "https://github.com/keycloak/keycloak/releases/expanded_assets/26.8.4",
        "license": "Apache-2.0"},
    "java": {"version": "25.0.5.1+2",
        "url": "https://github.com/adoptium/temurin25-binaries/releases/download/jdk-25.0.5.1%2B2/OpenJDK25U-jdk_x64_windows_hotspot_25.0.5.1_2.zip",
        "sha256": "849d380ab0a64d9098e7d3a2de28beb73841c3b255c8284f019ccd8748c5eb5b", "size": 141295462,
        "evidence": "https://github.com/adoptium/temurin25-binaries/releases/download/jdk-25.0.5.1%2B2/OpenJDK25U-jdk_x64_windows_hotspot_25.0.5.1_2.zip.sha256.txt",
        "license": "GPL-2.0-with-classpath-exception"},
}


class ReleaseRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, newurl):
        parsed = urlsplit(newurl)
        if parsed.scheme != "https" or parsed.hostname not in ("github.com", "release-assets.githubusercontent.com"):
            raise ValueError("unexpected release redirect")
        return super().redirect_request(request, fp, code, message, headers, newurl)


def prepare(name, *, directory=None):
    spec = PACKAGES[name]
    root = (directory or PROJECT/".local/oidc-tools"/(name+"-"+spec["version"].replace("+", "_"))).resolve()
    if not root.is_relative_to((PROJECT/".local").resolve()): raise ValueError("工具只能准备到项目.local目录")
    root.mkdir(parents=True, exist_ok=True)
    opener = build_opener(ProxyHandler({}), HTTPSHandler(context=ssl.create_default_context()), ReleaseRedirect())
    with opener.open(spec["evidence"], timeout=30) as response:
        evidence = response.read(1_000_000).decode("utf-8")
    if spec["sha256"] not in evidence: raise ValueError("release digest changed")
    archive = root/"release.zip"
    if not archive.exists():
        temporary = root/"release.partial"
        size = temporary.stat().st_size if temporary.exists() else 0
        if size > spec["size"]: raise ValueError("partial release exceeds pinned size")
        # 官方GitHub资产支持Range；保留已下载前缀，每批最多4个8MiB块，不跳过整包校验。
        chunk_size = 8*1048576
        def fetch(bounds):
            first, last = bounds
            request = Request(spec["url"], headers={"Range": f"bytes={first}-{last}"})
            with opener.open(request, timeout=45) as response:
                if response.status != 206 or response.headers.get("Content-Range") != f"bytes {first}-{last}/{spec['size']}":
                    raise ValueError("release server did not honor bounded Range")
                result = response.read(last-first+2)
            if len(result) != last-first+1: raise ValueError("incomplete release range")
            return result
        with temporary.open("ab") as output, ThreadPoolExecutor(max_workers=4) as workers:
            while size < spec["size"]:
                blocks = [(offset, min(offset+chunk_size, spec["size"])-1)
                          for offset in range(size, min(size+4*chunk_size, spec["size"]), chunk_size)]
                for data in workers.map(fetch, blocks):
                    output.write(data); output.flush(); size += len(data)
                    print(json.dumps({"event": "download", "package": name, "mib": size//1048576}), flush=True)
        temporary.rename(archive)
    digest = hashlib.sha256()
    with archive.open("rb") as stream:
        for data in iter(lambda: stream.read(1048576), b""): digest.update(data)
    if archive.stat().st_size != spec["size"] or digest.hexdigest() != spec["sha256"]:
        raise ValueError("release integrity mismatch")
    destination = root/"runtime"
    if destination.exists(): raise ValueError("runtime already exists; reuse it, never overwrite")
    with zipfile.ZipFile(archive) as source:
        for entry in source.infolist():
            path = Path(entry.filename)
            if path.is_absolute() or ".." in path.parts or "\\" in entry.filename or ":" in entry.filename:
                raise ValueError("unsafe release path")
        if sum(entry.file_size for entry in source.infolist()) > 2_000_000_000: raise ValueError("release extraction budget")
        source.extractall(destination)
    (root/"source.json").write_text(json.dumps(spec, indent=2), encoding="utf-8")
    return {"package": name, "version": spec["version"], "sha256": spec["sha256"], "runtime": str(destination), "started": False}


if __name__ == "__main__":
    with ThreadPoolExecutor(max_workers=2) as executor:
        for metadata in executor.map(prepare, PACKAGES): print(json.dumps(metadata), flush=True)
