"""固定来源/摘要的Windows PostgreSQL便携文件；不运行安装器、不注册服务、不启动数据库。"""

import argparse
import hashlib
import json
from pathlib import Path
import ssl
import sys
from urllib.request import HTTPSHandler, HTTPRedirectHandler, ProxyHandler, build_opener
import zipfile

PROJECT = Path(__file__).resolve().parents[1]
VERSION = "17.12-4"
FILENAME = f"postgresql-{VERSION}-windows-x64-binaries.zip"
URL = "https://get.enterprisedb.com/postgresql/"+FILENAME
SHA256 = "a8cc32b7b87f849fe02f53a07a08f5f3fea1941bd607d347f1454e0502806a08"
SIZE = 386261230


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs): return None


def prepare(root):
    root = root.resolve()
    if not root.is_relative_to((PROJECT/".local").resolve()):
        raise ValueError("只能在v2/.local下准备项目隔离工具")
    root.mkdir(parents=True, exist_ok=True)
    opener = build_opener(ProxyHandler({}), HTTPSHandler(context=ssl.create_default_context()), NoRedirect())
    with opener.open(URL+".sha256", timeout=30) as response:
        published = response.read(4096).decode("ascii").split()
    if published != [SHA256, FILENAME]:
        raise ValueError("发布方摘要与固定版本不符，停止，不自动换版本")
    archive = root/FILENAME
    if not archive.exists():
        part = root/(FILENAME+".partial")
        with opener.open(URL, timeout=30) as response, part.open("xb") as output:
            size, last = 0, 0
            while chunk := response.read(1024*1024):
                size += len(chunk)
                if size > SIZE: raise ValueError("下载超出固定文件大小")
                output.write(chunk)
                if size-last >= 50*1024*1024:
                    print(json.dumps({"event": "download", "mib": size//1048576}), flush=True); last = size
        part.rename(archive)
    digest = hashlib.sha256()
    with archive.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024*1024), b""): digest.update(chunk)
    if archive.stat().st_size != SIZE or digest.hexdigest() != SHA256:
        raise ValueError("归档大小或SHA256不符，不提取/运行")
    destination = root/"runtime"
    if destination.exists(): raise ValueError("运行文件目标必须全新；保留现有目录，不覆盖")
    licenses = []
    with zipfile.ZipFile(archive) as source:
        selected = []
        for entry in source.infolist():
            path = Path(entry.filename)
            if path.is_absolute() or ".." in path.parts or "\\" in entry.filename or ":" in entry.filename:
                raise ValueError("拒绝不安全的归档路径")
            # 只提取PostgreSQL所需文件；不提取或执行pgAdmin/StackBuilder/安装器。
            if path.name.lower() == "stackbuilder.exe":
                continue
            if entry.filename.startswith(("pgsql/bin/", "pgsql/lib/", "pgsql/share/")) or (
                    len(path.parts) == 2 and path.parts[0] == "pgsql"
                    and any(word in path.name.lower() for word in ("license", "licence", "copyright"))):
                selected.append(entry)
                if any(word in path.name.lower() for word in ("license", "licence", "copyright")) and not entry.is_dir():
                    licenses.append(entry.filename)
        if sum(entry.file_size for entry in selected) > 2_000_000_000:
            raise ValueError("提取内容超出项目工具预算")
        destination.mkdir()
        for entry in selected: source.extract(entry, destination)
    metadata = {"version": VERSION, "url": URL, "sha256_url": URL+".sha256", "sha256": SHA256,
        "license_source": "https://www.postgresql.org/about/licence/", "bundled_license_paths": licenses,
        "runtime": str(destination/"pgsql"), "executed": False, "registered_service": False}
    (root/"source.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
    return metadata


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"): sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=PROJECT/".local/postgresql"/VERSION)
    args = parser.parse_args()
    metadata = prepare(args.output_dir)
    print(json.dumps({key: metadata[key] for key in ("version", "sha256", "runtime", "executed", "registered_service")}, ensure_ascii=False))
