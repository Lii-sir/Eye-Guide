"""项目自有备份、验证和新目标恢复；不切换配置，不覆盖用户库。"""

import argparse
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.dont_write_bytecode = True

def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, help="与启动入口相同的字面配置文件；进程环境优先")
    sub = parser.add_subparsers(dest="operation", required=True)
    backup = sub.add_parser("backup", help="一致性备份到新目录；连接串仅从环境变量读取")
    backup.add_argument("--database-url-env", default="EYEGUIDE_DATABASE_URL")
    backup.add_argument("--output", type=Path, required=True)
    inspect = sub.add_parser("inspect", help="验证文件、迁移与表级摘要（PostgreSQL 完整记录需恢复后验证）")
    restore = sub.add_parser("restore", help="默认新文件/新数据库；没有覆盖/切换开关")
    for command in (inspect, restore):
        command.add_argument("--backup-dir", type=Path, required=True)
        command.add_argument("--expected-revision", help="默认匹配当前代码要求的迁移版本")
    for command in (backup, inspect, restore):
        command.add_argument("--pg-bin", type=Path, help="已安装的 pg_dump/pg_restore 所在目录")
    restore.add_argument("--target-sqlite", type=Path)
    restore.add_argument("--admin-url-env", default="EYEGUIDE_RESTORE_ADMIN_URL")
    restore.add_argument("--new-database", help="必须使用 eyeguide_restore_ 前缀且尚不存在")
    args = parser.parse_args()
    try:
        from eyeguide.adapters.identity_store import SCHEMA_REVISION
        from eyeguide.operations.backup import OperationError, backup_database, inspect_backup, restore_database
        from eyeguide.operations.deployment import load_configuration
    except ImportError as error:
        print(json.dumps({"ok": False, "code": "DEPENDENCY_MISSING", "module": error.name,
                          "action": "先在项目独立环境安装 uv.lock 中的后端依赖"}, ensure_ascii=False))
        return 1
    try:
        load_configuration(args.config)
        expected = getattr(args, "expected_revision", None) or SCHEMA_REVISION
        if args.operation == "backup":
            url = os.environ.get(args.database_url_env)
            if not url:
                raise OperationError("DATABASE_CONFIG_MISSING", "缺少指定的数据库连接环境变量")
            value = backup_database(url, args.output, args.pg_bin)
        elif args.operation == "inspect":
            value = inspect_backup(args.backup_dir, expected, args.pg_bin)
        else:
            value = restore_database(args.backup_dir, sqlite_target=args.target_sqlite,
                admin_url=os.environ.get(args.admin_url_env), new_database=args.new_database,
                expected_revision=expected, pg_bin=args.pg_bin)
        print(json.dumps({"operation": args.operation, "ok": True, "result": value}, ensure_ascii=False, indent=2))
        return 0
    except OperationError as error:
        print(json.dumps({"ok": False, "code": error.code, "message": str(error), "incomplete_target": error.target}, ensure_ascii=False))
    except Exception as error:
        # SQL/libpq 异常可能含主机、账号或连接串；不输出 traceback/异常原文。
        print(json.dumps({"ok": False, "code": "MAINTENANCE_FAILED", "error_type": type(error).__name__,
                          "message": "维护失败；原库未切换，新目标可能未完成，请勿启用"}, ensure_ascii=False))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
