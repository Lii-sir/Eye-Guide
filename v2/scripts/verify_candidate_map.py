"""复用运行中的候选，验证公开地标的真实高德路线；不采手机定位、不启动服务。"""

import argparse
import asyncio
import json
from pathlib import Path
import ssl
import time
from uuid import uuid4

from candidate import record, write_json
from verify_oidc import authorize


async def exercise(root):
    import httpx
    from eyeguide.contracts.navigation import NavigationView, PlaceResults

    state = record(root)
    if state.get("phase") != "ready" or state.get("map_mode") != "amap_configured_not_verified":
        raise ValueError("需要正在运行且明确配置高德的真实候选")
    credentials = json.loads((root/"synthetic-user.json").read_text(encoding="utf-8"))
    report = {"scope": "public_landmarks_api_exercise_not_physical_arrival", "result": "failed",
              "candidate_run_id": state["run_id"], "started_at_unix": time.time(),
              "personal_location_used": False, "android_verified": False, "stage": "identity"}
    timings = {}
    tokens = discovery = None
    device = route = None
    api = None
    cleanup = {}
    # 两个客户端均验证自己的测试CA，且不允许重定向到其他服务。
    async with httpx.AsyncClient(verify=ssl.create_default_context(cafile=state["idp_ca"]),
                                trust_env=False, timeout=15, follow_redirects=False) as agent:
        try:
            response = await agent.get(state["issuer"]+"/.well-known/openid-configuration")
            response.raise_for_status()
            discovery = response.json()
            if discovery["issuer"] != state["issuer"]:
                raise ValueError("issuer mismatch")
            # 只使用本候选合成账户；口令、授权码、令牌全程留在内存中。
            tokens = await authorize(agent, discovery, "eyeguide-android", state["test_redirect"],
                                     credentials["username"], credentials["password"])
            api = httpx.AsyncClient(base_url=state["api_base"],
                verify=ssl.create_default_context(cafile=state["api_ca"]), trust_env=False,
                timeout=20, follow_redirects=False, headers={"Authorization": "Bearer "+tokens["access_token"]})

            async def request(method, path, **kwargs):
                response = await api.request(method, path, **kwargs)
                if response.is_error:
                    # 不把异常URL、请求体或响应正文写入诊断输出。
                    error = response.json().get("error", {}).get("code")
                    allowed = {"MAP_UNAVAILABLE", "BUSY", "AUTH_EXPIRED", "REVISION_CONFLICT", "SESSION_CLOSED"}
                    report["error_code"] = error if error in allowed else "HTTP_ERROR"
                    raise RuntimeError("candidate API rejected request")
                response.raise_for_status()
                return response.json()

            report["stage"] = "map_status"
            status = await request("GET", "/api/v2/navigation/status")
            if status["provider"] != "amap" or not status["configured"] or status["is_demo"]:
                raise ValueError("not a configured real map")
            device = (await request("POST", "/api/v2/devices", json={"installation_id": str(uuid4()),
                "label": "public-map-acceptance", "app_version": "candidate"}))["device_id"]

            async def station(name):
                report["stage"] = "search_"+name
                start = time.monotonic()
                result = PlaceResults.model_validate(await request("POST", "/api/v2/navigation/places/search",
                    json={"keywords": name+"地铁站", "city": "北京市"}))
                timings[name+"_search_ms"] = round((time.monotonic()-start)*1000, 2)
                if result.provider != "amap" or result.is_demo:
                    raise ValueError("unexpected map provider")
                # 类型/稳定ID/规范名称共同核对；名称含“地铁站”的旅舍不具备站点身份。
                from eyeguide.domain.place_matching import normalized
                matches = [item for item in result.items if name in item.name and "地铁" in item.name
                    and item.provider == "amap" and item.kind == "metro_station" and item.type_code == "150500"
                    and normalized(item.name) == normalized(name+"地铁站") and item.district
                    and item.point.coordinate_system == "gcj02"
                    and 116.38 < item.point.longitude < 116.44 and 39.89 < item.point.latitude < 39.93]
                if len(matches) != 1:
                    raise ValueError("public landmark not found")
                selected = matches[0]
                report[name+"_candidate"] = {"place_id": selected.place_id, "kind": selected.kind,
                    "type_name": selected.type_name, "district": selected.district, "address": selected.address,
                    "rank": result.items.index(selected)+1}
                return selected

            origin = await station("王府井")
            # 避免瞬时测试请求触碰已有的每用户速率限制；不做自动重试或遍历POI。
            await asyncio.sleep(.55)
            destination = await station("东单")
            await asyncio.sleep(.55)
            ambiguous = PlaceResults.model_validate(await request("POST", "/api/v2/navigation/places/search",
                json={"keywords": "东单", "city": "北京市"}))
            report["ambiguous_search"] = {"query": "东单", "candidate_count": len(ambiguous.items),
                "kinds": sorted({item.kind for item in ambiguous.items}), "automatic_selection": False}
            assert len(ambiguous.items) > 1
            await asyncio.sleep(.55)
            report["stage"] = "walking_preview"
            start = time.monotonic()
            route = await request("POST", "/api/v2/navigation/routes", headers={"Idempotency-Key": str(uuid4())},
                json={"device_id": device, "origin": {"label": origin.name, "source": "manual",
                "point": origin.point.model_dump(), "place": origin.model_dump()}, "destination": destination.model_dump()})
            timings["walking_preview_ms"] = round((time.monotonic()-start)*1000, 2)
            preview = NavigationView.model_validate(route)
            assert preview.provider == "amap" and not preview.is_demo and preview.state == "preview"
            assert preview.origin == origin.point and preview.destination == destination.point
            assert preview.origin_place == origin and preview.destination_place == destination
            assert preview.progress_mode == "manual" and not preview.automatic_progress_available
            assert not preview.accessibility_verified and preview.distance_meters > 0
            assert all(step.target is None or step.target.coordinate_system == "gcj02" for step in preview.steps)
            report.update(provider="amap", origin=origin.name, destination=destination.name,
                coordinate_system="gcj02", distance_meters=preview.distance_meters,
                steps=len(preview.steps), automatic_progress_available=False, accessibility_verified=False)
            path = "/api/v2/navigation/routes/"+route["route_id"]
            report["stage"] = "manual_controls"
            # 明确的API演练：手动推进一次，不声称用户行走过或自动到达。
            route = await request("POST", path+"/confirm", json={"expected_revision": route["revision"]})
            assert route["state"] == "active"
            repeated = await request("POST", path+"/repeat", json={"expected_revision": route["revision"]})
            assert repeated["revision"] == route["revision"] and repeated["instruction"] == route["instruction"]
            route = await request("POST", path+"/advance", json={"expected_revision": route["revision"]})
            assert route["current_step_index"] == min(1, len(preview.steps)-1)
            route = await request("POST", path+"/end")
            assert route["state"] in ("cancelled", "completed")
            current = await request("GET", "/api/v2/navigation/current", params={"device_id": device})
            assert current["route"] is None
            report["stage"] = "stopped_result_rejected"
            late = await api.post(path+"/repeat", json={"expected_revision": route["revision"]})
            assert late.status_code == 409 and late.json()["error"]["code"] == "SESSION_CLOSED"
            report.update(result="passed", stage="finished", final_state=route["state"],
                          current_route_cleared=True, stopped_hint_rejected=True)
        except Exception as error:
            # 类型足以定位失败阶段；不回显带令牌/Key/位置的内部异常。
            report["error_type"] = type(error).__name__
        finally:
            if api is not None:
                if route and route.get("state") in ("preview", "active"):
                    try:
                        response = await api.post("/api/v2/navigation/routes/"+route["route_id"]+"/end")
                        cleanup["route_end"] = response.status_code == 200
                    except Exception: cleanup["route_end"] = False
                if device:
                    try:
                        response = await api.post("/api/v2/devices/"+device+"/revoke")
                        cleanup["synthetic_device_revoked"] = response.status_code == 200
                    except Exception: cleanup["synthetic_device_revoked"] = False
                await api.aclose()
            if tokens and discovery:
                try:
                    response = await agent.post(discovery["end_session_endpoint"], data={
                        "client_id": "eyeguide-android", "id_token_hint": tokens["id_token"]})
                    cleanup["idp_logout_accepted"] = response.status_code == 200
                except Exception: cleanup["idp_logout_accepted"] = False
    report.update(timings=timings, cleanup=cleanup)
    if not cleanup or not all(cleanup.values()):
        report["result"] = "failed"
    write_json(root/"map-verification.json", report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--exercise-public-route", action="store_true",
                        help="明确执行王府井→东单及东单歧义检索，调用3次搜索/1次步行，不代表实地导航")
    args = parser.parse_args()
    if not args.exercise_public_route:
        parser.error("请明确指定--exercise-public-route；不读取手机位置或默认为用户开始路线")
    try:
        result = asyncio.run(exercise(args.run_dir.resolve()))
    except Exception as error:
        result = {"result": "failed", "stage": "configuration", "error_type": type(error).__name__}
    print(json.dumps(result, ensure_ascii=True))
    return 0 if result["result"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
