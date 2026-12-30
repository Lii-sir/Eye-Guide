"""有界、按用户/设备隔离的路线状态与可选定位推进；不持久化GPS历史。"""

from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta, timezone
import hashlib
import json
import threading
from uuid import UUID, uuid4

from eyeguide.contracts.navigation import NavigationView, WalkingStepView, ProgressUpdate
from eyeguide.domain.identity import IdentityError
from eyeguide.domain.navigation import GeoPoint, WalkingRoute, Place
from eyeguide.domain.navigation_progress import blocker, ProgressWindow
from eyeguide.ports.navigation import WalkingMap
from eyeguide.runtime.connection_admission import MessageAdmission, UserQuota


@dataclass(frozen=True)
class OriginEvidence:
    source: str
    observed_at: datetime | None
    accuracy_meters: float | None


@dataclass(frozen=True)
class RouteRecord:
    route_id: UUID
    user_id: UUID
    device_id: UUID
    request_key: UUID
    fingerprint: str
    route: WalkingRoute
    origin_label: str
    destination_label: str
    source: str
    observed_at: datetime | None
    accuracy_meters: float | None
    state: str
    revision: int
    index: int
    expires_mono: float
    expires_at: datetime
    automatic_enabled: bool = False
    origin_place: Place | None = None
    destination_place: Place | None = None


class NavigationService:
    def __init__(self, provider: WalkingMap, clock):
        self.provider, self.clock = provider, clock
        self._records = {}
        self._rates = {}
        self._progress = {}  # 每条活动路线最多3个投影观测，既不入库也不记录坐标日志。
        self._lock = threading.RLock()
        self._slots = UserQuota(4, 1)
        self._closed = False

    def _now(self):
        return datetime.fromtimestamp(self.clock.wall_ms() / 1000, timezone.utc)

    def _prune(self):
        now = self.clock.monotonic()
        self._records = {key: record for key, record in self._records.items() if record.expires_mono > now}
        self._progress = {key: value for key, value in self._progress.items() if key in self._records
                          and self._records[key].state == "active" and self._records[key].automatic_enabled}
        self._rates = {key: value for key, value in self._rates.items() if now - value[1] < 60}

    def expire(self):
        with self._lock:
            self._prune()

    def close(self):
        with self._lock:
            self._closed = True
            self._records.clear()
            self._rates.clear()
            self._progress.clear()

    @contextmanager
    def _admit(self, user_id):
        with self._lock:
            if self._closed:
                raise IdentityError("SESSION_CLOSED", "路线服务已结束")
            self._prune()
            if user_id not in self._rates:
                if len(self._rates) >= 256:
                    raise IdentityError("BUSY", "地图请求用户配额已满", retryable=True)
                self._rates[user_id] = (MessageAdmission(self.clock, 2), self.clock.monotonic())
            rate = self._rates[user_id][0]
            self._rates[user_id] = rate, self.clock.monotonic()
            if not rate.allow_upload():
                raise IdentityError("BUSY", "地图请求过快，请稍后重试", retryable=True)
        ticket = self._slots.claim(user_id)
        if ticket is None:
            raise IdentityError("BUSY", "地图正在处理请求，请稍后重试", retryable=True)
        try:
            yield
        finally:
            self._slots.release(ticket)

    def search(self, user_id, keywords, city):
        with self._admit(user_id):
            return self.provider.search(keywords, city)

    def location_state(self, record):
        if record.source == "manual":
            return "manual"
        if record.observed_at is None or record.accuracy_meters is None:
            return "unavailable"
        age = (self._now() - record.observed_at).total_seconds()
        if age < -5:
            return "unavailable"
        if age > 30:
            return "stale"
        if record.accuracy_meters > 50:
            return "inaccurate"
        return "fresh"

    def _require_location(self, record):
        state = self.location_state(record)
        if state not in ("manual", "fresh"):
            message = {"stale": "定位已过期，请重新定位或明确选择手动起点",
                       "inaccurate": "定位精度不足，请重新定位或明确选择手动起点"}.get(state, "定位不可用，请检查设备时间和定位")
            raise IdentityError("LOCATION_UNAVAILABLE", message)

    def _by_key(self, user_id, key, fingerprint):
        for record in self._records.values():
            if record.user_id == user_id and record.request_key == key:
                if record.fingerprint != fingerprint:
                    raise IdentityError("IDEMPOTENCY_CONFLICT", "同一规划键不能用于不同路线")
                return record
        return None

    def plan(self, user_id, body, key, revalidate):
        fingerprint = hashlib.sha256(json.dumps(body.model_dump(mode="json"), sort_keys=True,
            ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
        with self._lock:
            self._prune()
            existing = self._by_key(user_id, key, fingerprint)
            if existing:
                return existing
            if len(self._records) >= 128:
                raise IdentityError("BUSY", "路线预览配额已满，请结束旧路线后重试", retryable=True)
        evidence = OriginEvidence(body.origin.source, body.origin.observed_at, body.origin.accuracy_meters)
        self._require_location(evidence)
        with self._admit(user_id):
            route = self.provider.walking(GeoPoint(**body.origin.point.model_dump()), GeoPoint(**body.destination.point.model_dump()))
            revalidate()  # 外部请求期间可能发生设备撤销/身份过期，不以旧权限提交预览。
            self._require_location(evidence)
            with self._lock:
                if self._closed:
                    raise IdentityError("SESSION_CLOSED", "路线服务已结束")
                self._prune()
                existing = self._by_key(user_id, key, fingerprint)
                if existing:
                    return existing
                records = dict(self._records)
                # 新预览使旧预览失效，短暂保留其幂等结果；不隐式取消已确认路线。
                for identifier, old in list(records.items()):
                    if old.user_id == user_id and old.device_id == body.device_id and old.state == "preview":
                        records[identifier] = replace(old, state="cancelled", revision=old.revision+1,
                            expires_mono=self.clock.monotonic()+300, expires_at=self._now()+timedelta(minutes=5))
                owned = [record for record in records.values() if record.user_id == user_id]
                for record in list(owned):
                    if len(owned) < 4:
                        break
                    if record.state in ("cancelled", "completed"):
                        records.pop(record.route_id)
                        owned.remove(record)
                if len(owned) >= 4:
                    raise IdentityError("BUSY", "本用户路线配额已满，请先结束旧路线", retryable=True)
                if len(records) >= 128:
                    raise IdentityError("BUSY", "路线配额已满", retryable=True)
                record = RouteRecord(uuid4(), user_id, body.device_id, key, fingerprint, route,
                    body.origin.label, body.destination.name, body.origin.source, body.origin.observed_at,
                    body.origin.accuracy_meters, "preview", 0, 0, self.clock.monotonic()+900, self._now()+timedelta(minutes=15),
                    origin_place=self.selected_place(body.origin.place), destination_place=self.selected_place(body.destination))
                records[record.route_id] = record
                self._records = records
                return record

    @staticmethod
    def selected_place(value):
        if value is None:
            return None
        data = value.model_dump()
        data["point"] = GeoPoint(**data["point"])
        return Place(**data)

    def get(self, user_id, route_id):
        with self._lock:
            record = self._records.get(route_id)
            if record is None or record.user_id != user_id:
                raise IdentityError("NOT_FOUND", "路线不存在或服务已重启，请重新规划")
            if record.expires_mono <= self.clock.monotonic():
                del self._records[route_id]
                self._progress.pop(route_id, None)
                raise IdentityError("ROUTE_EXPIRED", "路线已过期，请重新规划")
            return record

    def current(self, user_id, device_id):
        with self._lock:
            self._prune()
            records = [record for record in self._records.values() if record.user_id == user_id
                       and record.device_id == device_id and record.state in ("active", "preview")]
            return next((record for record in records if record.state == "active"), records[-1] if records else None)

    def forget_device(self, user_id, device_id):
        with self._lock:
            self._records = {key: record for key, record in self._records.items()
                             if not (record.user_id == user_id and record.device_id == device_id)}
            self._prune()

    def automatic_blocker(self, record):
        return "map_unavailable" if not self.provider.available else blocker(record.route, record.index)

    def choose_automatic(self, user_id, route_id, choice):
        with self._lock:
            record = self.get(user_id, route_id)
            if record.revision != choice.expected_revision:
                raise IdentityError("REVISION_CONFLICT", "路线版本已改变，请同步后重新选择")
            if record.state != "active":
                raise IdentityError("SESSION_CLOSED", "请先确认活动路线")
            if choice.enabled and not choice.data_use_acknowledged:
                raise IdentityError("BAD_MESSAGE", "请先阅读并确认定位数据使用说明")
            if choice.enabled and self.automatic_blocker(record):
                raise IdentityError("LOCATION_UNAVAILABLE", "缺少可靠同坐标系几何/相邻道路证据，当前仅支持手动推进")
            # 每次明确选择都是新版本，清除旧证据；重试须先同步，不能沿用旧窗口。
            record = replace(record, automatic_enabled=choice.enabled, revision=record.revision+1)
            self._records[route_id] = record
            self._progress.pop(route_id, None)
            return record

    def observe_progress(self, user_id, route_id, fix):
        with self._lock:
            record = self.get(user_id, route_id)
            if record.revision != fix.expected_revision:
                raise IdentityError("REVISION_CONFLICT", "路线版本已改变，请同步后重新选择")
            if record.state != "active" or not record.automatic_enabled:
                raise IdentityError("SESSION_CLOSED", "定位推进未启用或路线已结束")
            reason = self.automatic_blocker(record)
            advanced = False
            if reason:
                self._progress.pop(route_id, None)
                record = replace(record, automatic_enabled=False, revision=record.revision+1)
            else:
                window = self._progress.setdefault(route_id, ProgressWindow())
                advanced, reason = window.observe(record.route, record.index, fix, self.clock.wall_ms()/1000, self.clock.monotonic())
                if advanced:
                    record = replace(record, index=record.index+1, revision=record.revision+1)
                    self._progress.pop(route_id, None)
                    if self.automatic_blocker(record):
                        record = replace(record, automatic_enabled=False)
            self._records[route_id] = record
            return ProgressUpdate(route=self.view(record), advanced=advanced, reason=reason)

    def action(self, user_id, route_id, action, expected_revision=None):
        with self._lock:
            record = self.get(user_id, route_id)
            if action == "end":
                if record.state in ("cancelled", "completed"):
                    return record
                record = replace(record, state="cancelled", revision=record.revision+1, automatic_enabled=False)
            else:
                if action == "confirm" and record.state == "active":
                    return record
                if record.revision != expected_revision:
                    raise IdentityError("REVISION_CONFLICT", "路线步骤已改变，请刷新后重试")
                if record.state in ("cancelled", "completed"):
                    raise IdentityError("SESSION_CLOSED", "路线已结束")
                if action == "confirm":
                    self._require_location(record)
                    if any(other.user_id == user_id and other.device_id == record.device_id and other.state == "active"
                           for other in self._records.values()):
                        raise IdentityError("REVISION_CONFLICT", "请先结束本设备正在执行的路线")
                    record = replace(record, state="active", revision=record.revision+1,
                        expires_mono=self.clock.monotonic()+7200, expires_at=self._now()+timedelta(hours=2))
                elif action == "advance":
                    if record.state != "active":
                        raise IdentityError("BAD_MESSAGE", "请先确认路线")
                    index = record.index + 1
                    record = replace(record, index=min(index, len(record.route.steps)-1), revision=record.revision+1,
                                     state="completed" if index >= len(record.route.steps) else "active", automatic_enabled=False)
                elif action == "repeat":
                    return record
                else:
                    raise ValueError("unknown route action")
            self._records[route_id] = record
            self._progress.pop(route_id, None)
            if record.state in ("completed", "cancelled"):
                record = replace(record, expires_mono=self.clock.monotonic()+300, expires_at=self._now()+timedelta(minutes=5))
                self._records[route_id] = record
            return record

    def view(self, record):
        route = record.route
        instruction = ("已手动确认路线步骤完成，请核对目的地" if record.state == "completed" else
                       "路线已结束" if record.state == "cancelled" else
                       "请确认起终点和路线后开始手动导航" if record.state == "preview" else
                       "路线提示：" + route.steps[record.index].instruction)
        return NavigationView(route_id=record.route_id, revision=record.revision, state=record.state,
            provider=route.provider, is_demo=route.provider == "demo", origin_label=record.origin_label,
            destination_label=record.destination_label, origin=asdict(route.origin),
            origin_place=asdict(record.origin_place) if record.origin_place else None,
            destination_place=asdict(record.destination_place) if record.destination_place else None,
            destination=asdict(route.destination), distance_meters=route.distance_meters,
            duration_seconds=route.duration_seconds,
            steps=[WalkingStepView(instruction=step.instruction, distance_meters=step.distance_meters,
                    road=step.road, target=asdict(step.target) if step.target else None) for step in route.steps],
            current_step_index=record.index, instruction=instruction, location_state=self.location_state(record),
            expires_at=record.expires_at, progress_mode="conservative_auto" if record.automatic_enabled else "manual",
            automatic_progress_available=self.automatic_blocker(record) is None,
            automatic_progress_blocker=self.automatic_blocker(record))
