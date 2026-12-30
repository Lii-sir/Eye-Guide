"""把已批准本地资产注册到V2私有目录：权重同盘硬链接，配置独立生成，原文件不变。"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT/"src"))
sys.dont_write_bytecode = True


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024*1024), b""):
            h.update(chunk)
    return h.hexdigest()


def link_file(source, destination):
    source = source.resolve(strict=True)
    if not source.is_file(): raise ValueError("source must be a file")
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        if not destination.samefile(source): raise ValueError("refuse to replace an existing asset")
    else:
        # 无跨卷复制回退：失败明确报告，不能悄悄复制大权重或移动原文件。
        os.link(source, destination)
    return {"bytes": source.stat().st_size, "sha256": digest(destination), "method": "hardlink"}


def write_owned(path, contents):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        if path.read_bytes() != contents: raise ValueError("refuse to overwrite existing configuration")
    else:
        with path.open("xb") as stream: stream.write(contents)


def register(args):
    import yaml
    from eyeguide.operations.assets import asset_path
    root = args.target.resolve()
    validate_target(root, getattr(args, "allow_external_target", False))
    os.environ["EYEGUIDE_ASSET_DIR"] = str(root)
    weights = {"obstacles": args.obstacles, "blind_weights": args.blind_weights}
    manifest = {"format": 1, "weights": {}, "samples": {}, "third_party": {}}
    for name, source in weights.items():
        manifest["weights"][name] = link_file(source, asset_path(name))
    source_config = yaml.safe_load(args.blind_config.read_text(encoding="utf-8"))
    # 只保留推理必需内容；训练数据路径和远程预训练下载不是运行时依赖。
    from eyeguide.adapters.paddle_blind_road import without_pretrained
    config = {"model": without_pretrained(source_config["model"]), "val_dataset": {
        "num_classes": source_config["val_dataset"]["num_classes"],
        "transforms": source_config["val_dataset"]["transforms"]}}
    write_owned(asset_path("blind_config"), yaml.safe_dump(config, allow_unicode=True, sort_keys=False).encode())
    for name in ("config.json", "preprocessor_config.json"):
        value = json.loads((args.depth_dir/name).read_text(encoding="utf-8"))
        value.pop("_name_or_path", None)
        write_owned(asset_path("depth")/name, (json.dumps(value, indent=2)+"\n").encode())
    manifest["weights"]["depth"] = link_file(args.depth_dir/"model.safetensors", asset_path("depth")/"model.safetensors")
    source = args.paddleseg_root.resolve(strict=True)
    if not (source/"paddleseg/__init__.py").is_file() or not (source/"LICENSE").is_file():
        raise ValueError("PaddleSeg source and LICENSE required")
    files = sorted((source/"paddleseg").rglob("*.py"))
    if any(path.is_symlink() for path in files): raise ValueError("source symlinks are not imported")
    for path in [source/"LICENSE", *files]:
        link_file(path, asset_path("paddleseg")/path.relative_to(source))
    try:
        if (source/".git").exists():
            revision = subprocess.run(["git", "-C", str(source), "rev-parse", "HEAD"], capture_output=True, text=True, timeout=10)
            revision = revision.stdout.strip() if revision.returncode == 0 else "user-supplied-local-source"
        else:
            revision = "user-supplied-local-source"  # 不把上级应用仓库的HEAD误当成第三方源码版本。
    except OSError:
        revision = "user-supplied-local-source"  # 解压发布包也可登记；Git不是推理/启动依赖。
    manifest["third_party"]["paddleseg"] = {"license": "Apache-2.0", "source": "https://github.com/PaddlePaddle/PaddleSeg",
        "revision": revision, "python_files": len(files)}
    for name, value in (("obstacle_sample", args.obstacle_sample), ("blind_sample", args.blind_sample)):
        if value: manifest["samples"][name] = link_file(value, asset_path(name))
    write_owned(root/"assets.json", (json.dumps(manifest, indent=2)+"\n").encode())
    print(json.dumps({"registered": True, "asset_dir": str(root), "weight_files": len(manifest["weights"]),
                      "third_party_python_files": len(files), "original_files_moved_or_rewritten": False}))


def validate_target(root, allow_external=False):
    root = Path(root).resolve()
    if not root.is_relative_to((PROJECT/".local").resolve()) and not allow_external:
        raise ValueError("外部生产资产目录须显式指定--allow-external-target")
    if root == Path(root.anchor) or root == PROJECT or any(root.is_relative_to(path) for path in
        (PROJECT/"src", PROJECT/"scripts", PROJECT.parent/".git", PROJECT.parent/"v1")):
        raise ValueError("refuse code, metadata or historical private directory")
    if root.exists() and any(root.iterdir()):
        manifest = root/"assets.json"
        if not manifest.is_file() or json.loads(manifest.read_text(encoding="utf-8")).get("format") != 1:
            raise ValueError("refuse an existing nonempty directory without owned asset manifest")


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"): stream.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description=__doc__)
    for flag in ("obstacles", "blind-weights", "blind-config", "depth-dir", "paddleseg-root"):
        p.add_argument("--"+flag, type=Path, required=True)
    p.add_argument("--target", type=Path, default=PROJECT/".local/assets")
    p.add_argument("--allow-external-target", action="store_true", help="明确登记到独立生产资产目录；仍不覆盖已有文件")
    p.add_argument("--obstacle-sample", type=Path)
    p.add_argument("--blind-sample", type=Path)
    try: register(p.parse_args())
    except Exception as error:
        print(json.dumps({"registered": False, "error_type": type(error).__name__, "action": "检查明确源路径/同盘硬链接及独立配置；不覆盖或移动原文件"}))
        raise SystemExit(1)
