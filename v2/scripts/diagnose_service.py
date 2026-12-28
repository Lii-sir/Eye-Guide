"""只读运维诊断：HTTPS 就绪/认证/本人会话 + 可选本机汇总快照。

不读取全局 HTTP 指标，不绕过 TLS，不打印令牌。--snapshot-file 仅用于
有本机文件权限的运维人员；文件应来自目标实例，不可放在静态下载目录。
"""

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import ssl
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, ProxyHandler, Request, build_opener
from uuid import UUID

TIPS = {"AUTH_REQUIRED": "检查签名令牌、issuer/audience 与设备授权；不要把令牌粘贴进日志",
        "AUTH_EXPIRED": "重新取得有效访问令牌", "FORBIDDEN": "检查账户或设备权限",
        "NOT_FOUND": "检查本人会话；他人的会话也按未找到处理",
        "DEVICE_REVOKED": "设备已撤销，需要重新授权",
        "MODEL_UNAVAILABLE": "检查 /readyz、工作器状态和本机原因计数",
        "BUSY": "检查连接/图像配额、上传速率、等待和在途任务",
        "INTERNAL_ERROR": "检查存储、实例租约和本机脱敏原因计数"}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # 不把 Authorization 随跳转带到其他地址，也不允许 HTTPS 降级。
        return None


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="https://localhost:8443")
    parser.add_argument("--ca", type=Path, help="测试 CA；不指定则使用系统信任库")
    parser.add_argument("--token-file", type=Path, help="只读取，不打印；用于本人身份和会话检查")
    parser.add_argument("--session-id", type=UUID)
    parser.add_argument("--snapshot-file", type=Path, help="仅本机运维可读的 runtime-diagnostics.json")
    args = parser.parse_args(argv)
    parsed = urlsplit(args.base_url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path not in ("", "/"):
        parser.error("需要无凭据/查询参数的 HTTPS 服务根地址")
    if args.session_id and not args.token_file:
        parser.error("本人会话诊断需要 --token-file")
    output = {"scope": "HTTPS checks use the supplied user's existing permissions; snapshot is local operator data"}
    failed = False
    try:
        context = ssl.create_default_context(cafile=str(args.ca) if args.ca else None)
        opener = build_opener(ProxyHandler({}), HTTPSHandler(context=context), NoRedirect())
        token = args.token_file.read_text(encoding="utf-8").strip() if args.token_file else None
        if token is not None and (not token or len(token) > 16384 or any(c in token for c in "\r\n")):
            raise ValueError("invalid token file")

        def fetch(path, authenticated=False):
            headers = {"Authorization": "Bearer " + token} if authenticated else {}
            request = Request(args.base_url.rstrip("/") + path, headers=headers)
            try:
                response = opener.open(request, timeout=5)
            except HTTPError as error:
                response = error
            with response:
                payload = response.read(65537)
                if len(payload) > 65536:
                    raise ValueError("oversize diagnostic response")
                body = json.loads(payload)
                if not isinstance(body, dict):
                    raise ValueError("invalid diagnostic response")
                return response.status, body

        checks = [("health", "/healthz"), ("readiness", "/readyz")]
        if token:
            checks.append(("authentication", "/api/v2/me"))
        if args.session_id:
            checks.append(("session", f"/api/v2/assist-sessions/{args.session_id}"))
        for name, route in checks:
            try:
                status, body = fetch(route, name in ("authentication", "session"))
                view = {"http_status": status}
                if status != 200:
                    error = body.get("error") if isinstance(body.get("error"), dict) else {}
                    code = error.get("code", "HTTP_ERROR")
                    view["code"] = code if code in TIPS else "HTTP_ERROR"
                    view["action"] = TIPS.get(code, "检查就绪原因、服务日志与本机快照")
                    request_id = error.get("request_id")
                    if request_id:
                        try:
                            view["request_id"] = str(UUID(str(request_id)))
                        except ValueError:
                            pass
                    failed = True
                if name == "health":
                    view["alive"] = body.get("alive") is True
                elif name == "readiness":
                    view.update(ready=body.get("ready") is True, reason=body.get("reason"), inference=body.get("inference"))
                    failed |= not view["ready"]
                elif name == "authentication":
                    view["authenticated"] = status == 200
                elif status == 200:
                    view.update(state=body.get("state"), end_reason=body.get("end_reason"), summary=body.get("summary"))
                output[name] = view
            except (OSError, URLError, ValueError, TypeError):
                output[name] = {"code": "NETWORK_TLS_OR_RESPONSE_ERROR", "action": "检查进程、地址、CA/证书和 HTTPS 网络；不关闭验证"}
                failed = True
    except (OSError, ValueError):
        output["configuration"] = {"code": "LOCAL_CA_OR_TOKEN_FILE_ERROR", "action": "检查本地 CA/令牌文件；不输出文件内容"}
        failed = True

    if args.snapshot_file:
        try:
            with args.snapshot_file.open("r", encoding="utf-8") as stream:
                raw = stream.read(65537)
            if len(raw) > 65536:
                raise ValueError("oversize snapshot")
            snapshot = json.loads(raw)
            if (not isinstance(snapshot, dict) or snapshot.get("schema_version") != 1
                    or snapshot.get("scope") != "one_process_since_start"):
                raise ValueError("unknown snapshot")
            age = (datetime.now(timezone.utc) - datetime.fromisoformat(snapshot["generated_at"])).total_seconds()
            output["operator_snapshot"] = snapshot
            output["snapshot_age_seconds"] = round(age, 2)
            output["snapshot_stale"] = age > 15 or age < -5
            failed |= output["snapshot_stale"]
        except (OSError, ValueError, KeyError, TypeError):
            output["operator_snapshot"] = {"code": "SNAPSHOT_UNAVAILABLE", "action": "确认已启用且属于目标实例；不要授予普通用户全局快照权限"}
            failed = True
    print(json.dumps(output, ensure_ascii=False, indent=2))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
