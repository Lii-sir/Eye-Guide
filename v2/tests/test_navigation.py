"""P5最小闭环：真实适配的受控回放和正式身份/状态边界，不调用付费地图。"""

from contextlib import ExitStack
from datetime import datetime, timezone
from io import BytesIO
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from fastapi.testclient import TestClient
from pydantic import ValidationError
from eyeguide.adapters.amap_walking import AmapWalking, DemoWalking
from eyeguide.adapters.identity_store import IdentityDatabase
from eyeguide.application.navigation_service import NavigationService
from eyeguide.contracts.navigation import PlanWalkingRoute
from eyeguide.domain.identity import IdentityError
from eyeguide.domain.navigation import GeoPoint
from eyeguide.entrypoints.api.v2_app import create_app
from identity_support import TokenFixture, migrate


class Clock:
    def __init__(self):
        self.base = time.time()
        self.elapsed = 0.
    def wall_ms(self): return (self.base + self.elapsed) * 1000
    def monotonic(self): return self.elapsed


def body(device_id=None):
    return {"device_id": str(device_id or uuid4()), "origin": {"label": "手动起点", "source": "manual",
        "point": {"longitude": 116.4, "latitude": 39.9, "coordinate_system": "gcj02"}},
        "destination": {"place_id": "test-end", "name": "手动终点", "address": "测试",
            "point": {"longitude": 116.401, "latitude": 39.901, "coordinate_system": "gcj02"}}}


class NavigationTests(unittest.TestCase):
    def test_amap_metadata_ranking_distinguishes_station_entrance_hotel_and_missing_data(self):
        provider = AmapWalking("fixture-key")
        rows = [
            {"id": "hotel", "name": "青年旅舍(东单地铁站店)", "typecode": "100100", "type": "住宿服务;旅馆招待所", "address": "测试商户地址"},
            {"id": "entrance", "name": "东单地铁站A口", "typecode": "150501", "type": "交通设施服务;地铁站;出入口"},
            {"id": "station", "name": "东单(地铁站)", "typecode": "150500", "type": "交通设施服务;地铁站;地铁站",
             "pname": "北京市", "cityname": "北京市", "adname": "东城区", "address": "东单北大街"},
            {"id": "unknown", "name": "东单地铁站", "address": [], "type": [], "adname": []},
        ]
        for row in rows:
            row["location"] = "116.418,39.908"
        with patch.object(provider, "_request", return_value={"status": "1", "pois": rows+[rows[2]]}):
            places = provider.search("东单地铁站", "北京市")
            exits = provider.search("东单地铁站出入口", "北京市")
        self.assertEqual(places[0].place_id, "station")
        self.assertEqual(exits[0].place_id, "entrance")
        self.assertEqual(len(places), 4)  # 相同供应商ID去重，不截断/混淆候选身份。
        self.assertEqual((places[0].provider, places[0].kind, places[0].district), ("amap", "metro_station", "东城区"))
        by_id = {place.place_id: place for place in places}
        self.assertEqual(by_id["hotel"].kind, "poi")
        self.assertEqual(by_id["unknown"].kind, "unknown")
        self.assertIsNone(by_id["unknown"].district)
        self.assertEqual(by_id["unknown"].address, "")

    def test_selected_place_metadata_survives_preview_and_mismatched_origin_is_rejected(self):
        request = body()
        request["destination"].update(provider="demo", kind="poi", type_name="测试地点", district="测试区")
        request["origin"]["place"] = {**request["destination"], "place_id": "chosen-origin", "name": "手动起点",
                                        "point": request["origin"]["point"]}
        service = NavigationService(DemoWalking(), Clock())
        record = service.plan(uuid4(), PlanWalkingRoute.model_validate(request), uuid4(), lambda: None)
        view = service.view(record)
        self.assertEqual(view.state, "preview")  # 搜索/选择/排序不隐式确认路线。
        self.assertEqual(view.origin_place.place_id, "chosen-origin")
        self.assertEqual(view.destination_place.district, "测试区")
        request["origin"]["place"]["point"] = request["destination"]["point"]
        with self.assertRaises(ValidationError):
            PlanWalkingRoute.model_validate(request)

    def test_amap_empty_walking_result_keeps_no_route_or_guidance(self):
        # 高德成功响应但无paths仍属不可用；不能变成Demo、空路线或安全提示。
        provider = AmapWalking("fixture-key")
        service = NavigationService(provider, Clock())
        user = uuid4()
        with patch.object(provider, "_request", return_value={"status": "1", "route": {"paths": []}}):
            with self.assertRaises(IdentityError) as error:
                service.plan(user, PlanWalkingRoute.model_validate(body()), uuid4(), lambda: None)
        self.assertEqual(error.exception.code, "MAP_UNAVAILABLE")
        self.assertIn("未找到步行路线", error.exception.message)
        self.assertFalse(service._records)

    def test_amap_replay_search_gps_conversion_and_bounded_steps(self):
        provider = AmapWalking("fixture-key", "fixture-secret")
        payloads = [{"status": "1", "pois": [{"id": "test-poi", "name": "测试点", "address": [], "location": "116.4,39.9"}]},
            {"status": "1", "locations": "116.006,39.004"},
            {"status": "1", "route": {"paths": [{"distance": "100", "duration": "80", "steps": [
                {"instruction": "测试步行提示", "distance": "100", "road": [], "polyline": "116.006,39.004;116.1,39.1"}]}]}}]
        with patch("eyeguide.adapters.amap_walking.build_opener") as build:
            build.return_value.open.side_effect = [BytesIO(json.dumps(value).encode()) for value in payloads]
            places = provider.search("测试+点", "北京")
            route = provider.walking(GeoPoint(116, 39, "wgs84"), GeoPoint(116.1, 39.1))
            calls = build.return_value.open.call_args_list
        self.assertEqual(len(places), 1)
        self.assertEqual(route.origin, GeoPoint(116.006, 39.004))
        self.assertEqual(route.steps[0].target, route.destination)
        self.assertEqual(len(route.steps[0].polyline), 2)
        self.assertFalse(route.progress_context_complete)
        self.assertEqual(route.steps[0].road, "")
        parameters = parse_qs(urlsplit(calls[2].args[0]).query)
        self.assertEqual(parameters["origin"], ["116.006000,39.004000"])
        self.assertTrue(parameters["sig"][0])
        self.assertEqual(parameters["output"], ["JSON"])
        self.assertTrue(all(call.kwargs["timeout"] == 5 for call in calls))
        signed_search = parse_qs(urlsplit(calls[0].args[0]).query)
        self.assertEqual(urlsplit(calls[0].args[0]).path, "/v5/place/text")
        self.assertEqual(signed_search["sig"], ["f8a7e59e711ce78b178f388579c93e96"])

    def test_missing_key_transport_and_quota_errors_do_not_echo_secrets_or_fall_back(self):
        for provider in (AmapWalking(""), AmapWalking("CHANGE_ME")):
            with self.assertRaises(IdentityError) as error:
                provider.search("test", "test")
            self.assertEqual(error.exception.code, "MAP_UNAVAILABLE")
        with patch("eyeguide.adapters.amap_walking.build_opener") as build:
            build.return_value.open.side_effect = OSError("private-key GPS request-url")
            with self.assertRaises(IdentityError) as error:
                AmapWalking("private-key").search("test", "test")
            self.assertNotIn("private-key", str(error.exception))
            build.return_value.open.side_effect = None
            build.return_value.open.return_value = BytesIO(b'{"status":"0","infocode":"10003"}')
            with self.assertRaises(IdentityError) as quota:
                AmapWalking("private-key").search("test", "test")
            self.assertFalse(quota.exception.retryable)

    def test_signed_api_manual_route_idempotency_revision_and_owner_boundaries(self):
        with tempfile.TemporaryDirectory() as directory, ExitStack() as cleanup:
            database = IdentityDatabase("sqlite:///" + (Path(directory)/"nav.db").as_posix())
            cleanup.callback(database.close)
            migrate(database)
            tokens = TokenFixture(); clock = Clock()
            navigation = NavigationService(DemoWalking(), clock)
            app = create_app(database, tokens.verifier, navigation_service=navigation)
            headers = {"Authorization": "Bearer " + tokens.token()}
            with tokens.mock_jwks(), TestClient(app) as client:
                self.assertEqual(client.get("/api/v2/navigation/status").status_code, 401)
                self.assertTrue(client.get("/api/v2/navigation/status", headers=headers).json()["is_demo"])
                device = client.post("/api/v2/devices", headers=headers, json={"installation_id": str(uuid4()),
                    "label": "fixture", "app_version": "0.2.0"}).json()["device_id"]
                search = client.post("/api/v2/navigation/places/search", headers=headers, json={"keywords": "测试", "city": "北京"})
                self.assertEqual(search.status_code, 200)
                key = str(uuid4()); request = body(device)
                route = client.post("/api/v2/navigation/routes", headers={**headers, "Idempotency-Key": key}, json=request).json()
                self.assertEqual(route["state"], "preview")
                path = "/api/v2/navigation/routes/" + route["route_id"]
                again = client.post("/api/v2/navigation/routes", headers={**headers, "Idempotency-Key": key}, json=request)
                self.assertEqual(again.json()["route_id"], route["route_id"])
                changed = {**request, "origin": {**request["origin"], "label": "another"}}
                self.assertEqual(client.post("/api/v2/navigation/routes", headers={**headers, "Idempotency-Key": key}, json=changed).status_code, 409)
                foreign = {"Authorization": "Bearer " + tokens.token(subject="bob")}
                self.assertEqual(client.get(path, headers=foreign).status_code, 404)
                self.assertEqual(client.post(path+"/end", headers=foreign).status_code, 404)
                active = client.post(path+"/confirm", headers=headers, json={"expected_revision": 0}).json()
                self.assertEqual(active["state"], "active")
                step = client.post(path+"/advance", headers=headers, json={"expected_revision": active["revision"]}).json()
                self.assertEqual(step["current_step_index"], 1)
                self.assertEqual(client.post(path+"/advance", headers=headers, json={"expected_revision": active["revision"]}).status_code, 409)
                repeated = client.post(path+"/repeat", headers=headers, json={"expected_revision": step["revision"]}).json()
                self.assertEqual(repeated["revision"], step["revision"])
                done = client.post(path+"/advance", headers=headers, json={"expected_revision": step["revision"]}).json()
                self.assertEqual(done["state"], "completed")
                self.assertEqual(done["progress_mode"], "manual")
                self.assertEqual(done["speech_priority"], "normal")
                self.assertFalse(done["accessibility_verified"])
                self.assertIsNone(client.get("/api/v2/navigation/current", headers=headers, params={"device_id": device}).json()["route"])
                clock.elapsed += 1
                preview_key = str(uuid4())
                old_preview = client.post("/api/v2/navigation/routes", headers={**headers,"Idempotency-Key": preview_key}, json=request).json()
                fresh = client.post("/api/v2/navigation/routes", headers={**headers,"Idempotency-Key": str(uuid4())}, json=request).json()
                retried = client.post("/api/v2/navigation/routes", headers={**headers,"Idempotency-Key": preview_key}, json=request).json()
                self.assertEqual(retried["route_id"], old_preview["route_id"])
                self.assertEqual(retried["state"], "cancelled")
                fresh_path = "/api/v2/navigation/routes/" + fresh["route_id"]
                client.post(fresh_path+"/confirm", headers=headers, json={"expected_revision": 0})
                self.assertEqual(client.post(fresh_path+"/end", headers=headers).json()["state"], "cancelled")
                self.assertEqual(client.post(fresh_path+"/repeat", headers=headers, json={"expected_revision": 2}).status_code, 409)
                client.post(f"/api/v2/devices/{device}/revoke", headers=headers)
                self.assertEqual(client.get("/api/v2/navigation/routes/"+fresh["route_id"], headers=headers).status_code, 404)

    def test_location_stale_accuracy_expiry_and_restart_are_explicit(self):
        clock = Clock(); service = NavigationService(DemoWalking(), clock)
        user = uuid4(); request = body()
        missing_system = body()
        del missing_system["origin"]["point"]["coordinate_system"]
        with self.assertRaises(ValidationError):
            PlanWalkingRoute.model_validate(missing_system)
        request["origin"].update(source="device", observed_at=datetime.fromtimestamp(clock.base-31, timezone.utc).isoformat(), accuracy_meters=5)
        with self.assertRaises(IdentityError) as stale:
            service.plan(user, PlanWalkingRoute.model_validate(request), uuid4(), lambda: None)
        self.assertIn("过期", stale.exception.message)
        request["origin"].update(observed_at=datetime.fromtimestamp(clock.base, timezone.utc).isoformat(), accuracy_meters=80)
        with self.assertRaises(IdentityError) as inaccurate:
            service.plan(user, PlanWalkingRoute.model_validate(request), uuid4(), lambda: None)
        self.assertIn("精度", inaccurate.exception.message)
        request["origin"]["source"] = "manual"
        planned = service.plan(user, PlanWalkingRoute.model_validate(request), uuid4(), lambda: None)
        clock.elapsed += 901
        with self.assertRaises(IdentityError) as expired:
            service.get(user, planned.route_id)
        self.assertEqual(expired.exception.code, "ROUTE_EXPIRED")
        with self.assertRaises(IdentityError) as restarted:
            NavigationService(DemoWalking(), clock).get(user, planned.route_id)
        self.assertEqual(restarted.exception.code, "NOT_FOUND")
        ending = NavigationService(DemoWalking(), clock)
        with self.assertRaises(IdentityError) as late:
            ending.plan(user, PlanWalkingRoute.model_validate(request), uuid4(), ending.close)
        self.assertEqual(late.exception.code, "SESSION_CLOSED")
        self.assertFalse(ending._records)
