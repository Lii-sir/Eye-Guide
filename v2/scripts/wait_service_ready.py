"""systemd启动门控：只检查回环HTTPS就绪，不加载模型、输出响应正文或跳过证书验证。"""

import argparse
import json
from pathlib import Path
import ssl
import sys
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPSHandler, ProxyHandler, build_opener

from diagnose_service import NoRedirect


def wait_ready(base, ca, timeout, issuer=None, *, opener=None, clock=time.monotonic, sleep=time.sleep):
    address = urlsplit(base)
    if (address.scheme != "https" or address.hostname not in ("127.0.0.1", "localhost", "::1")
            or address.username or address.password or address.query or address.fragment or address.path not in ("", "/")):
        raise ValueError("loopback HTTPS service root required")
    path = "/readyz"
    if issuer:
        identity = urlsplit(issuer)
        if identity.scheme != "https" or not identity.hostname or identity.username or identity.password or identity.query or identity.fragment:
            raise ValueError("HTTPS issuer required")
        path = identity.path.rstrip("/")+"/.well-known/openid-configuration"
    if not 1 <= timeout <= 600: raise ValueError("bounded timeout required")
    if opener is None:
        opener = build_opener(ProxyHandler({}), HTTPSHandler(context=ssl.create_default_context(cafile=str(ca))), NoRedirect())
    deadline = clock()+timeout
    while clock() < deadline:
        try:
            try: response = opener.open(base.rstrip("/")+path, timeout=min(3, max(.1, deadline-clock())))
            except HTTPError as error: response = error
            with response:
                raw = response.read(65537)
                if len(raw) > 65536: raise ValueError("response too large")
                value = json.loads(raw)
                if response.status == 200 and isinstance(value, dict):
                    if (value.get("issuer") == issuer if issuer else value.get("ready") is True):
                        return True
        except Exception:
            pass  # 底层异常可能含URL；只返回有限失败，不转发内部文本。
        sleep(min(1, max(0, deadline-clock())))
    return False


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"): stream.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--base-url", required=True)
    p.add_argument("--ca", type=Path, required=True)
    p.add_argument("--timeout-seconds", type=float, default=180)
    p.add_argument("--issuer", help="指定时检查该issuer的OIDC发现文档；不检查模拟身份")
    args = p.parse_args()
    try: ready = wait_ready(args.base_url, args.ca, args.timeout_seconds, args.issuer)
    except Exception: ready = False
    print(json.dumps({"ready": ready, "check": "oidc_discovery" if args.issuer else "api_readiness"}))
    raise SystemExit(0 if ready else 1)
