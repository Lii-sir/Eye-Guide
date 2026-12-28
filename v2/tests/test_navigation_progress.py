"""纯合成局部坐标：有效推进、岔路/差定位拒绝和正式鉴权停止边界，不调用地图。"""

from contextlib import ExitStack
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
import tempfile
import unittest
from uuid import uuid4

from fastapi.testclient import TestClient
from eyeguide.adapters.identity_store import IdentityDatabase
from eyeguide.application.navigation_service import NavigationService
from eyeguide.contracts.navigation import AutomaticProgressChoice, PlanWalkingRoute, ProgressFix
from eyeguide.domain.identity import IdentityError
from eyeguide.domain.navigation import GeoPoint, WalkingRoute, WalkingStep
from eyeguide.entrypoints.api.v2_app import create_app
from identity_support import TokenFixture, migrate
from test_navigation import Clock, body


def point(x, y=0):
    return GeoPoint(x/111320, y/111320, "wgs84")  # 赤道附近纯合成坐标，非个人位置。


class SyntheticMap:
    name, available = "demo", True
    def __init__(self, ambiguous=False):
        self.route = WalkingRoute("demo", point(0), point(120), 120, 120, (
            WalkingStep("合成步骤一", 60, target=point(60), polyline=(point(0), point(60))),
            WalkingStep("合成步骤二", 60, target=point(120), polyline=(point(60), point(120)))),
            progress_context_complete=True,
            ambiguous_paths=((point(0, 3), point(120, 3)),) if ambiguous else ())
    def walking(self, origin, destination): return self.route


def fix(clock, revision, sequence, x, y=0, accuracy=1, age=0, system="wgs84"):
    p = point(x, y)
    return ProgressFix(expected_revision=revision, sequence=sequence,
        point={"longitude": p.longitude, "latitude": p.latitude, "coordinate_system": system},
        observed_at=datetime.fromtimestamp(clock.wall_ms()/1000-age, timezone.utc), accuracy_meters=accuracy)


class NavigationProgressTests(unittest.TestCase):
    def active(self, provider=None):
        clock = Clock(); service = NavigationService(provider or SyntheticMap(), clock); user = uuid4()
        record = service.plan(user, PlanWalkingRoute.model_validate(body()), uuid4(), lambda: None)
        record = service.action(user, record.route_id, "confirm", 0)
        return clock, service, user, record

    def test_consecutive_forward_evidence_advances_one_then_requires_manual_finish(self):
        clock, service, user, record = self.active()
        with self.assertRaises(IdentityError):
            service.choose_automatic(user, record.route_id, AutomaticProgressChoice(expected_revision=1, enabled=True))
        record = service.choose_automatic(user, record.route_id,
            AutomaticProgressChoice(expected_revision=1, enabled=True, data_use_acknowledged=True))
        for sequence, (at, x) in enumerate(((0, 50), (4, 58), (8.5, 70)), 1):
            clock.elapsed = at
            result = service.observe_progress(user, record.route_id, fix(clock, record.revision, sequence, x))
            self.assertEqual(result.advanced, sequence == 3)
        self.assertEqual(result.route.current_step_index, 1)
        self.assertEqual(result.route.state, "active")
        self.assertEqual(result.route.progress_mode, "manual")
        self.assertEqual(result.route.automatic_progress_blocker, "manual_finish_required")
        self.assertFalse(service._progress)
        with self.assertRaises(IdentityError) as duplicate:
            service.observe_progress(user, record.route_id, fix(clock, record.revision, 3, 70))
        self.assertEqual(duplicate.exception.code, "REVISION_CONFLICT")

    def test_ambiguity_unreliable_or_missing_context_never_advances(self):
        for options, reason in (({"accuracy": 20}, "inaccurate"), ({"age": 6}, "stale"),
                                ({"system": "gcj02"}, "coordinate_unavailable"), ({"y": 8}, "off_route"),
                                ({"x": 40}, "inconsistent")):
            clock, service, user, record = self.active()
            record = service.choose_automatic(user, record.route_id,
                AutomaticProgressChoice(expected_revision=1, enabled=True, data_use_acknowledged=True))
            service.observe_progress(user, record.route_id, fix(clock, record.revision, 1, 50))
            clock.elapsed = 4
            result = service.observe_progress(user, record.route_id, fix(clock, record.revision, 2, **{"x": 58, **options}))
            self.assertFalse(result.advanced); self.assertEqual(result.reason, reason)
            self.assertFalse(service._progress[record.route_id].samples)
        clock, service, user, record = self.active(SyntheticMap(ambiguous=True))
        record = service.choose_automatic(user, record.route_id,
            AutomaticProgressChoice(expected_revision=1, enabled=True, data_use_acknowledged=True))
        result = service.observe_progress(user, record.route_id, fix(clock, record.revision, 1, 50))
        self.assertEqual(result.reason, "ambiguous"); self.assertFalse(result.advanced)
        # 适配器没有完整道路上下文时，不能强行启用。
        provider = SyntheticMap()
        provider.route = replace(provider.route, progress_context_complete=False)
        clock, service, user, record = self.active(provider)
        self.assertEqual(service.view(record).automatic_progress_blocker, "context_missing")
        with self.assertRaises(IdentityError):
            service.choose_automatic(user, record.route_id,
                AutomaticProgressChoice(expected_revision=1, enabled=True, data_use_acknowledged=True))

    def test_signed_position_endpoint_owner_revision_and_stop_cleanup(self):
        with tempfile.TemporaryDirectory() as directory, ExitStack() as cleanup:
            database = IdentityDatabase("sqlite:///"+(Path(directory)/"navigation.db").as_posix())
            cleanup.callback(database.close); migrate(database)
            tokens = TokenFixture(); clock = Clock(); service = NavigationService(SyntheticMap(), clock)
            app = create_app(database, tokens.verifier, navigation_service=service)
            headers = {"Authorization": "Bearer "+tokens.token()}
            with tokens.mock_jwks(), TestClient(app) as client:
                device = client.post("/api/v2/devices", headers=headers, json={"installation_id": str(uuid4()),
                    "label": "synthetic", "app_version": "test"}).json()["device_id"]
                record = client.post("/api/v2/navigation/routes", headers={**headers, "Idempotency-Key": str(uuid4())}, json=body(device)).json()
                path = "/api/v2/navigation/routes/"+record["route_id"]
                client.post(path+"/confirm", headers=headers, json={"expected_revision": 0})
                enabled = client.post(path+"/automatic-progress", headers=headers,
                    json={"expected_revision": 1, "enabled": True, "data_use_acknowledged": True})
                self.assertEqual(enabled.status_code, 200)
                data = fix(clock, 2, 1, 50).model_dump(mode="json")
                self.assertEqual(client.post(path+"/position", json=data).status_code, 401)
                foreign = {"Authorization": "Bearer "+tokens.token(subject="other")}
                self.assertEqual(client.post(path+"/position", headers=foreign, json=data).status_code, 404)
                self.assertEqual(client.post(path+"/position", headers=headers, json=data).json()["reason"], "collecting")
                stopped = client.post(path+"/end", headers=headers).json()
                self.assertEqual(stopped["progress_mode"], "manual"); self.assertFalse(service._progress)
                data["expected_revision"] = stopped["revision"]
                self.assertEqual(client.post(path+"/position", headers=headers, json=data).status_code, 409)
                self.assertEqual(next(iter(service._records.values())).state, "cancelled")
