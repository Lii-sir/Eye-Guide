"""P5交互联调：选起终点→预览确认→手动推进/重复/结束；不播放实际语音。"""

import argparse
import json
from pathlib import Path
import ssl
import sys
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPSHandler, ProxyHandler, Request, build_opener
from uuid import UUID, uuid4

from diagnose_service import NoRedirect


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="https://localhost:8443")
    parser.add_argument("--ca", type=Path)
    parser.add_argument("--token-file", required=True, type=Path)
    parser.add_argument("--city", default="北京")
    parser.add_argument("--origin", default="")
    parser.add_argument("--destination", default="")
    parser.add_argument("--demo-exercise", action="store_true", help="仅显式演示地图可自动验证闭环；真实路线必须人工确认")
    parser.add_argument("--client-state-file", type=Path,
                        default=Path(__file__).resolve().parents[1] / ".local/navigation-cli/installation-id")
    args = parser.parse_args()
    base = urlsplit(args.base_url)
    if base.scheme != "https" or not base.hostname or base.username or base.password or base.query or base.fragment or base.path not in ("", "/"):
        parser.error("需要没有凭据/查询参数的HTTPS服务根地址")
    route = None
    try:
        token = args.token_file.read_text(encoding="utf-8").strip()
        if not token or len(token) > 16384 or "\n" in token or "\r" in token:
            raise ValueError("invalid token file")
        opener = build_opener(ProxyHandler({}), HTTPSHandler(context=ssl.create_default_context(cafile=str(args.ca) if args.ca else None)), NoRedirect())
        def request(path, body=None, method="GET", key=None, *, timeout=20, attempts=3):
            headers = {"Authorization": "Bearer " + token, "Content-Type": "application/json"}
            if key:
                headers["Idempotency-Key"] = key
            for attempt in range(attempts):
                try:
                    response = opener.open(Request(args.base_url.rstrip("/") + path,
                        data=json.dumps(body, ensure_ascii=False).encode() if body is not None else None,
                        headers=headers, method=method), timeout=timeout)
                except HTTPError as error:
                    response = error
                with response:
                    raw = response.read(2_000_001)
                    if len(raw) > 2_000_000:
                        raise ValueError("response too large")
                    value = json.loads(raw)
                    if response.status == 429 and attempt < attempts-1:
                        time.sleep(1)
                        continue
                    if response.status >= 400:
                        error = value.get("error", {})
                        print(json.dumps({"code": error.get("code", "HTTP_ERROR"),
                                          "message": error.get("message", "路线请求失败"),
                                          "request_id": error.get("request_id")}, ensure_ascii=False))
                        raise RuntimeError("navigation request failed")
                    return value

        status = request("/api/v2/navigation/status")
        print(json.dumps(status, ensure_ascii=False))
        if not status["configured"]:
            print("路线服务尚未配置。请由维护者在服务端配置高德Web Key；不要把Key放进客户端。")
            return 1
        if args.demo_exercise and not status["is_demo"]:
            print("自动演练仅用于演示地图，真实路线需要手动选择和确认。")
            return 1
        state = args.client_state_file.resolve()
        repository = Path(__file__).resolve().parents[2]
        if state.is_relative_to(repository / "v1") or state.is_relative_to(repository / ".git"):
            raise ValueError("V1 read-only")
        if state.exists():
            installation = str(UUID(state.read_text(encoding="utf-8").strip()))
        else:
            state.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            installation = str(uuid4())
            with state.open("x", encoding="utf-8") as stream:
                stream.write(installation)
        device = request("/api/v2/devices", {"installation_id": installation, "label": "P5 route client",
                                            "app_version": "0.2.0"}, "POST")["device_id"]
        current = request("/api/v2/navigation/current?device_id=" + device)["route"]
        if current and current["state"] == "active":
            print("本设备已有活动路线；先显示并继续该路线。")
            route = current
        else:
            def choose(keyword, label, demo_index):
                keyword = keyword or ("演示" if args.demo_exercise else input(label + "关键词：").strip())
                result = request("/api/v2/navigation/places/search", {"keywords": keyword, "city": args.city}, "POST")
                if not result["items"]:
                    raise ValueError("no places")
                for index, item in enumerate(result["items"], 1):
                    area = " ".join(dict.fromkeys(item.get(key) for key in ("province", "city", "district") if item.get(key)))
                    print(f"{index}. {item['name']} | {item.get('type_name') or '类型未提供'} | "
                          f"{area or '区域未提供'} | {item['address'] or '详细地址未提供'} | "
                          f"来源：{item.get('provider') or '未提供'}")
                selected = demo_index if args.demo_exercise else int(input("选择编号："))-1
                if not 0 <= selected < len(result["items"]):
                    raise ValueError("invalid place selection")
                return result["items"][selected]
            start = choose(args.origin, "起点", 0)
            destination = choose(args.destination, "目的地", 1)
            route = request("/api/v2/navigation/routes", {"device_id": device,
                "origin": {"label": start["name"], "point": start["point"], "source": "manual", "place": start},
                "destination": destination}, "POST", str(uuid4()))
            print(f"{'演示路线' if route['is_demo'] else '高德步行路线'}：{route['origin_label']} → {route['destination_label']}，"
                  f"约{route['distance_meters']:.0f}米，{len(route['steps'])}步。未验证无障碍通行。")
            if not args.demo_exercise and input("输入“确认”开始手动推进，其他输入取消：").strip() != "确认":
                route = request(f"/api/v2/navigation/routes/{route['route_id']}/end", method="POST")
                return 0
            route = request(f"/api/v2/navigation/routes/{route['route_id']}/confirm", {"expected_revision": route["revision"]}, "POST")
        repeated = False
        while route["state"] == "active":
            print(route["instruction"])
            action = ("repeat" if not repeated else "advance") if args.demo_exercise else input("n=确认完成当前步，r=重复，q=结束：").strip()
            repeated = True
            operation = {"n": "advance", "r": "repeat", "q": "end", "advance": "advance", "repeat": "repeat"}.get(action)
            if not operation:
                continue
            route = request(f"/api/v2/navigation/routes/{route['route_id']}/{operation}",
                            None if operation == "end" else {"expected_revision": route["revision"]}, "POST")
        print(json.dumps({"state": route["state"], "instruction": route["instruction"],
                          "provider": route["provider"], "is_demo": route["is_demo"], "progress_mode": route["progress_mode"]}, ensure_ascii=False))
        return 0
    except KeyboardInterrupt:
        print("已停止本机交互，正在尝试结束服务端路线。")
        return 130
    except Exception:
        print("路线操作未完成，请检查服务状态、定位/选点和凭据；没有回显密钥或内部异常。")
        return 1
    finally:
        if route and route.get("state") in ("preview", "active"):
            try:
                request(f"/api/v2/navigation/routes/{route['route_id']}/end", method="POST", timeout=3, attempts=1)
            except Exception:
                print("服务端路线结束未确认；重新连接可检查当前路线，失效期限不会被延长。")


if __name__ == "__main__":
    raise SystemExit(main())
