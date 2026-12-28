"""V2 身份库备份/验证/独立恢复；不覆盖已有目标，不自动切换服务。"""

from datetime import datetime, timezone
from contextlib import closing, contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import tempfile
from uuid import uuid4

from sqlalchemy.engine import make_url
from eyeguide.adapters.identity_store import SCHEMA_REVISION

PROJECT = Path(__file__).resolve().parents[3]
PRIMARY_KEYS = {"alembic_version": ("version_num",), "users": ("id",), "devices": ("id",),
    "user_settings": ("user_id",), "assist_sessions": ("id",),
    "request_deduplications": ("user_id", "operation", "key"), "runtime_instances": ("id",)}


class OperationError(RuntimeError):
    def __init__(self, code, message, target=None):
        super().__init__(message)
        self.code = code
        self.target = target


def output_path(path):
    path = Path(path).resolve()
    if path.is_relative_to(PROJECT.parent / "v1"):
        raise OperationError("V1_READ_ONLY", "禁止写入 V1")
    if path.is_relative_to(PROJECT.parent / ".git"):
        raise OperationError("GIT_METADATA_READ_ONLY", "运行数据或恢复目标不能写入 Git 元数据目录")
    return path


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def supported_revisions():
    from alembic.config import Config
    from alembic.script import ScriptDirectory
    return {revision.revision for revision in ScriptDirectory.from_config(Config(str(PROJECT / "alembic.ini"))).walk_revisions()}


def database_summary(connection, backend):
    """在一致性快照内逐批哈希记录；清单仅保留计数/摘要，不输出个人字段。"""
    if backend == "sqlite":
        names = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
    else:
        names = {row[0] for row in connection.execute("SELECT tablename FROM pg_tables WHERE schemaname='public'")}
    if not {"alembic_version", "users", "devices"}.issubset(names) or names - PRIMARY_KEYS.keys():
        raise OperationError("NOT_V2_IDENTITY_DATABASE", "仅支持 V2 Alembic 身份/会话库；拒绝未知业务表或 V1/原型库")
    revisions = connection.execute("SELECT version_num FROM alembic_version").fetchall()
    if len(revisions) != 1 or revisions[0][0] not in supported_revisions():
        raise OperationError("UNKNOWN_MIGRATION", "迁移版本未知，请使用匹配版本的维护工具")
    tables = {}
    for name in sorted(names):
        order = ",".join('"' + key + '"' for key in PRIMARY_KEYS[name])
        cursor = connection.execute(f'SELECT * FROM "{name}" ORDER BY {order}')
        columns = [item[0] for item in cursor.description]
        count, digest = 0, hashlib.sha256()
        while rows := cursor.fetchmany(500):
            for row in rows:
                value = json.dumps(dict(zip(columns, row)), sort_keys=True, ensure_ascii=False,
                                   default=str, allow_nan=False, separators=(",", ":"))
                digest.update(value.encode("utf-8") + b"\n")
                count += 1
        tables[name] = {"rows": count, "sha256": digest.hexdigest()}
    return {"revision": revisions[0][0], "tables": tables}


def open_sqlite_readonly(path):
    path = Path(path).resolve()
    if not path.is_file():
        raise OperationError("SQLITE_SOURCE_MISSING", "SQLite 源文件不存在，不会自动创建空源库")
    return sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=5)


def sqlite_summary(path):
    with closing(open_sqlite_readonly(path)) as connection:
        if connection.execute("PRAGMA integrity_check").fetchall() != [("ok",)] or connection.execute("PRAGMA foreign_key_check").fetchone():
            raise OperationError("DATABASE_INTEGRITY_FAILED", "SQLite 完整性或外键检查失败")
        return database_summary(connection, "sqlite")


def pg_parameters(url):
    url = make_url(url)
    if url.drivername != "postgresql+psycopg" or not url.database:
        raise OperationError("POSTGRES_URL_REQUIRED", "需要环境变量中的 postgresql+psycopg URL")
    allowed = {"sslmode", "sslrootcert", "sslcert", "sslkey", "connect_timeout"}
    if set(url.query) - allowed:
        raise OperationError("POSTGRES_OPTIONS_UNSUPPORTED", "仅接受显式 TLS 和连接超时选项")
    values = url.translate_connect_args(username="user", database="dbname")
    values.update(url.query)
    values["connect_timeout"] = 5
    return values


def pg_connect(url, database=None):
    import psycopg
    values = pg_parameters(url)
    if database:
        values["dbname"] = database
    connection = psycopg.connect(**values, autocommit=True)
    connection.execute("SET TIME ZONE 'UTC'")
    return connection


def pg_environment(url, database=None):
    # 连接串/密码只通过子进程环境传递，不出现在命令行、清单或日志。
    values = pg_parameters(url)
    env = {key: value for key, value in os.environ.items() if not key.startswith("PG")}
    for key, target in {"host": "PGHOST", "port": "PGPORT", "user": "PGUSER", "password": "PGPASSWORD",
                        "dbname": "PGDATABASE", "sslmode": "PGSSLMODE", "sslrootcert": "PGSSLROOTCERT",
                        "sslcert": "PGSSLCERT", "sslkey": "PGSSLKEY"}.items():
        if key in values:
            env[target] = str(values[key])
    if database:
        env["PGDATABASE"] = database
    env["PGCONNECT_TIMEOUT"] = "5"
    env["PGAPPNAME"] = "eyeguide-maintenance"
    return env


def pg_tool(name, directory=None):
    path = Path(directory) / (name + (".exe" if os.name == "nt" else "")) if directory else shutil.which(name)
    if not path or not Path(path).is_file():
        raise OperationError("PG_TOOLS_MISSING", "需要与源服务器同主版本的 pg_dump/pg_restore；本工具不安装系统组件")
    return str(path)


def run_pg(tool, arguments, *, env=None):
    result = subprocess.run([tool, *arguments], env=env, capture_output=True, timeout=300)
    if result.returncode:
        raise OperationError("PG_TOOL_FAILED", "PostgreSQL 工具失败；检查版本、权限、连接和服务端日志（不回显连接凭据）")
    return result.stdout.decode("utf-8", errors="replace")


def require_pg_major(tool, expected):
    version = run_pg(tool, ["--version"])
    found = re.search(r"PostgreSQL\) (\d+)", version)
    if not found or int(found[1]) != expected:
        raise OperationError("PG_VERSION_MISMATCH", "PostgreSQL 客户端与备份/服务器主版本必须一致")


@contextmanager
def pg_restore_list(tool, payload):
    # 新库由template0自带public；只跳过归档中的同名SCHEMA创建项，保留所有表/数据/约束。
    # 不用--clean/drop、不改源归档，也不忽略pg_restore的其他错误。
    listing = run_pg(tool, ["--list", str(payload)])
    lines = [";"+line if re.match(r"^\d+;\s+\d+\s+\d+\s+SCHEMA\s+-\s+public(?:\s|$)", line) else line
             for line in listing.splitlines()]
    descriptor, name = tempfile.mkstemp(prefix="eyeguide-restore-", suffix=".list")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            stream.write("\n".join(lines)+"\n")
        yield name
    finally:
        Path(name).unlink(missing_ok=True)


def backup_database(url, destination, pg_bin=None):
    target = output_path(destination)
    if target.exists():
        raise OperationError("BACKUP_TARGET_EXISTS", "备份目录必须是新目录，不覆盖已有备份")
    parsed = make_url(url)
    backend = "sqlite" if parsed.drivername in ("sqlite", "sqlite+pysqlite") else "postgresql"
    if backend == "sqlite" and (not parsed.database or parsed.database == ":memory:" or parsed.query):
        raise OperationError("SQLITE_FILE_REQUIRED", "SQLite 备份需要文件库")
    if backend == "postgresql":
        pg_parameters(url)
        dump = pg_tool("pg_dump", pg_bin)
        restore = pg_tool("pg_restore", pg_bin)
    target.mkdir(parents=True, mode=0o700)
    major = None
    if backend == "sqlite":
        payload = target / "database.sqlite"
        with closing(open_sqlite_readonly(parsed.database)) as source, closing(sqlite3.connect(payload)) as copied:
            source.backup(copied)
        summary = sqlite_summary(payload)
    else:
        payload = target / "database.dump"
        with pg_connect(url) as source:
            major = int(source.execute("SHOW server_version_num").fetchone()[0]) // 10000
            require_pg_major(dump, major)
            require_pg_major(restore, major)
            source.execute("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY")
            snapshot = source.execute("SELECT pg_export_snapshot()").fetchone()[0]
            summary = database_summary(source, "postgresql")
            run_pg(dump, ["--format=custom", "--no-owner", "--no-acl", "--snapshot=" + snapshot,
                          "--schema=public", "--file=" + str(payload)], env=pg_environment(url))
            source.rollback()
        run_pg(restore, ["--list", str(payload)])
    release = os.environ.get("EYEGUIDE_RELEASE_REVISION")
    if release and not re.fullmatch(r"[0-9a-f]{7,40}", release):
        raise OperationError("RELEASE_REVISION_INVALID", "EYEGUIDE_RELEASE_REVISION 需要已知 Git 提交的十六进制标识")
    if not release:
        release = subprocess.run(["git", "rev-parse", "HEAD"], cwd=PROJECT, capture_output=True, text=True).stdout.strip() if shutil.which("git") else "unknown"
    version = re.search(r'^version = "([^"]+)"', (PROJECT / "pyproject.toml").read_text(encoding="utf-8"), re.MULTILINE)[1]
    manifest = {"format_version": 1, "created_at": datetime.now(timezone.utc).isoformat(), "backend": backend,
        "payload": payload.name, "payload_sha256": sha256(payload), "summary": summary,
        "code_revision": release or "unknown", "app_version": version, "lock_sha256": sha256(PROJECT / "uv.lock"),
        "postgres_major": major, "contains_private_database": True}
    (target / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest


def inspect_backup(directory, expected_revision=None, pg_bin=None):
    directory = Path(directory).resolve()
    manifest_path = directory / "manifest.json"
    if not manifest_path.is_file() or manifest_path.stat().st_size > 32768:
        raise OperationError("BACKUP_INCOMPLETE", "缺少有效清单；未完成的备份不能恢复")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    backend = manifest.get("backend")
    name = {"sqlite": "database.sqlite", "postgresql": "database.dump"}.get(backend)
    if manifest.get("format_version") != 1 or not name or manifest.get("payload") != name:
        raise OperationError("BACKUP_FORMAT_UNSUPPORTED", "不支持的备份格式")
    payload = directory / name
    if payload.is_symlink() or not payload.is_file() or sha256(payload) != manifest.get("payload_sha256"):
        raise OperationError("BACKUP_HASH_MISMATCH", "备份载荷缺失或摘要不一致")
    revision = manifest["summary"]["revision"]
    if revision not in supported_revisions() or expected_revision and revision != expected_revision:
        raise OperationError("SCHEMA_INCOMPATIBLE", "备份迁移版本与目标代码不兼容；禁止原库降级")
    if backend == "sqlite":
        if sqlite_summary(payload) != manifest["summary"]:
            raise OperationError("BACKUP_CONTENT_MISMATCH", "表级计数/记录摘要不一致")
    else:
        restore = pg_tool("pg_restore", pg_bin)
        require_pg_major(restore, manifest["postgres_major"])
        run_pg(restore, ["--list", str(payload)])
    return manifest


def restore_database(directory, *, sqlite_target=None, admin_url=None, new_database=None,
                     expected_revision=SCHEMA_REVISION, pg_bin=None):
    manifest = inspect_backup(directory, expected_revision, pg_bin)  # 在创建任何目标前先验证。
    if manifest["backend"] == "sqlite":
        if admin_url or new_database:
            raise OperationError("RESTORE_TARGET_MISMATCH", "SQLite 备份只能恢复到新的 SQLite 文件")
        target = output_path(sqlite_target or Path(directory).resolve().parent / ("restored-" + uuid4().hex[:12] + ".sqlite"))
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            descriptor = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            os.close(descriptor)
        except FileExistsError:
            raise OperationError("RESTORE_TARGET_EXISTS", "拒绝覆盖已有数据库文件") from None
        try:
            with closing(open_sqlite_readonly(Path(directory) / "database.sqlite")) as source, closing(sqlite3.connect(target)) as copied:
                source.backup(copied)
            summary = sqlite_summary(target)
        except Exception:
            raise OperationError("RESTORE_TARGET_INCOMPLETE", "新文件未完成；原库未切换，不得启用失败目标", str(target)) from None
        destination = str(target)
    else:
        if sqlite_target or not admin_url:
            raise OperationError("RESTORE_ADMIN_REQUIRED", "PostgreSQL 恢复需要独立维护连接环境变量")
        name = new_database or "eyeguide_restore_" + uuid4().hex[:16]
        if not re.fullmatch(r"eyeguide_restore_[a-z0-9_]{1,40}", name):
            raise OperationError("RESTORE_DATABASE_NAME_INVALID", "新库名必须为 eyeguide_restore_ 前缀的小写独立目标")
        tool = pg_tool("pg_restore", pg_bin)
        from psycopg import sql
        with pg_connect(admin_url) as admin:
            if admin.execute("SELECT 1 FROM pg_database WHERE datname=%s", (name,)).fetchone():
                raise OperationError("RESTORE_TARGET_EXISTS", "拒绝恢复到已有数据库")
            if int(admin.execute("SHOW server_version_num").fetchone()[0]) // 10000 != manifest["postgres_major"]:
                raise OperationError("PG_VERSION_MISMATCH", "恢复服务器与备份主版本必须一致")
            admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(sql.Identifier(name)))
        try:
            payload = Path(directory).resolve() / "database.dump"
            with pg_restore_list(tool, payload) as listing:
                run_pg(tool, ["--exit-on-error", "--single-transaction", "--no-owner", "--no-acl", "--dbname=" + name,
                              "--use-list="+listing, str(payload)], env=pg_environment(admin_url, name))
            with pg_connect(admin_url, name) as restored:
                restored.execute("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY")
                summary = database_summary(restored, "postgresql")
                restored.rollback()
        except Exception:
            raise OperationError("RESTORE_TARGET_INCOMPLETE", "新库未完成；原库未切换，不得启用失败目标", name) from None
        destination = name
    if summary != manifest["summary"]:
        raise OperationError("RESTORE_VERIFICATION_FAILED", "新目标校验失败；禁止切换，保留原库和失败目标供维护者检查", destination)
    return {"target": destination, "verified": True, "summary": summary, "switched": False,
            "next": "停止服务、检查版本/迁移与记录一致性，经维护者明确批准后另行切换；本工具不修改配置"}
