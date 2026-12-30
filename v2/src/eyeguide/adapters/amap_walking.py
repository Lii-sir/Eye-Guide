"""高德Web服务步行适配：固定HTTPS、有限响应、明确坐标系，不记录请求URL。"""

import json
import hashlib
import os
import ssl
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, HTTPSHandler, ProxyHandler, build_opener

from eyeguide.domain.identity import IdentityError
from eyeguide.domain.navigation import GeoPoint, Place, WalkingRoute, WalkingStep
from eyeguide.domain.place_matching import rank_places


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def point_from_text(value):
    longitude, latitude = str(value).split(",")
    return GeoPoint(float(longitude), float(latitude), "gcj02")


def optional_text(value, limit):
    if not isinstance(value, str):
        return None
    value = " ".join(value.split()).strip()
    return value[:limit] or None


def place_kind(type_code, type_name):
    # 高德150500/150501为地铁主点/出入口，仅在供应商边界解释。
    types = (type_name or "").split(";")
    if type_code in ("150500", "150501"):
        if type_name and "地铁站" not in types:
            return "unknown"
        return "metro_entrance" if type_code == "150501" else "metro_station"
    if "地铁站" in types:
        if type_code and not type_code.startswith("1505"):
            return "unknown"
        return "metro_entrance" if "出入口" in types else "metro_station"
    if "公交车站" in types:
        return "bus_stop"
    if any(value in types for value in ("火车站", "轻轨站")):
        return "rail_station"
    if "出入口" in types:
        return "entrance"
    return "poi" if type_code or type_name else "unknown"


class AmapWalking:
    name = "amap"

    def __init__(self, key=None, signing_secret=None):
        self._key = (key if key is not None else os.environ.get("EYEGUIDE_AMAP_WEB_API_KEY", "")).strip()
        self._signing_secret = signing_secret if signing_secret is not None else os.environ.get("EYEGUIDE_AMAP_SIGNING_SECRET", "")
        self.available = bool(self._key and self._key != "CHANGE_ME")

    def _request(self, path, parameters):
        if not self.available:
            raise IdentityError("MAP_UNAVAILABLE", "请先配置高德 Web 服务 Key；地图当前不可用")
        try:
            values = {**parameters, "key": self._key}
            values.setdefault("output", "JSON")
            if self._signing_secret:
                # 严格实现高德现有签名协议；先签UTF-8原始参数，再编码URL。
                canonical = "&".join(f"{key}={values[key]}" for key in sorted(values)) + self._signing_secret
                values["sig"] = hashlib.md5(canonical.encode("utf-8")).hexdigest()
            url = "https://restapi.amap.com/" + path + "?" + urlencode(values)
            opener = build_opener(ProxyHandler({}), HTTPSHandler(context=ssl.create_default_context()), NoRedirect())
            with opener.open(url, timeout=5) as response:
                raw = response.read(2_000_001)
            if len(raw) > 2_000_000:
                raise ValueError("response too large")
            result = json.loads(raw)
            if not isinstance(result, dict):
                raise ValueError("invalid response")
        except Exception:
            # urllib异常可能包含完整URL（Key/GPS/关键词）；绝不转发/记录原异常。
            raise IdentityError("MAP_UNAVAILABLE", "地图请求超时或响应无效，请稍后重试", retryable=True) from None
        if str(result.get("status")) != "1":
            code = str(result.get("infocode", ""))
            if code in ("10003", "10004"):
                raise IdentityError("MAP_UNAVAILABLE", "地图服务方配额或频率已超限，请稍后检查配额", retryable=code == "10004")
            message = ("地图 Key、服务权限或服务端白名单不符合要求，请检查高德配置" if code.startswith("100") else
                       "地图暂时无法完成请求，请检查输入或稍后重试")
            raise IdentityError("MAP_UNAVAILABLE", message, retryable=not code.startswith("100"))
        return result

    def search(self, keywords, city):
        result = self._request("v5/place/text", {"keywords": keywords, "region": city, "city_limit": "true",
                                                  "page_size": "10", "page_num": "1", "output": "json"})
        try:
            places = []
            seen = set()
            for item in result.get("pois", [])[:10]:
                if not item.get("location"):
                    continue
                name = item["name"]
                address = optional_text(item.get("address"), 256) or ""
                if not isinstance(name, str) or not name or len(name) > 128:
                    continue
                if not isinstance(item.get("id"), str) or not item["id"] or len(item["id"]) > 128 or item["id"] in seen:
                    continue
                seen.add(item["id"])
                type_code = optional_text(item.get("typecode"), 32)
                type_name = optional_text(item.get("type"), 128)
                places.append(Place(item["id"], name, address, point_from_text(item["location"]),
                    provider=self.name, kind=place_kind(type_code, type_name), type_name=type_name, type_code=type_code,
                    province=optional_text(item.get("pname"), 64), city=optional_text(item.get("cityname"), 64),
                    district=optional_text(item.get("adname"), 64)))
            return rank_places(places, keywords)
        except (KeyError, TypeError, ValueError, AttributeError):
            raise IdentityError("MAP_UNAVAILABLE", "地图地点结果格式无效，请重试", retryable=True) from None

    def walking(self, origin, destination):
        points = [origin, destination]
        gps_indices = [index for index, point in enumerate(points) if point.coordinate_system == "wgs84"]
        def text(point):
            return f"{point.longitude:.6f},{point.latitude:.6f}"
        try:
            if gps_indices:
                converted = self._request("v3/assistant/coordinate/convert", {
                    "locations": "|".join(text(points[index]) for index in gps_indices), "coordsys": "gps"})
                values = converted["locations"].split(";")
                if len(values) != len(gps_indices):
                    raise ValueError("coordinate conversion mismatch")
                for index, value in zip(gps_indices, values):
                    points[index] = point_from_text(value)
            result = self._request("v3/direction/walking", {"origin": text(points[0]), "destination": text(points[1])})
            paths = result.get("route", {}).get("paths") or []
            if not paths:
                raise IdentityError("MAP_UNAVAILABLE", "未找到步行路线，请更换起终点")
            path = paths[0]
            if not 1 <= len(path["steps"]) <= 256:
                raise ValueError("unsupported step count")
            steps = []
            point_count = 0
            for step in path["steps"]:
                polyline = step.get("polyline")
                values = polyline.split(";") if isinstance(polyline, str) and polyline else []
                target = point_from_text(values[-1]) if values else None
                coordinates = ()
                # 几何超界时不抽稀伪造精度，也不阻止原有手动路线；只保留目标点。
                if 2 <= len(values) <= 256 and point_count+len(values) <= 4096:
                    try:
                        coordinates = tuple(point_from_text(value) for value in values)
                    except ValueError:
                        coordinates = ()
                point_count += len(coordinates)
                road = step.get("road") if isinstance(step.get("road"), str) else ""
                steps.append(WalkingStep(step["instruction"], float(step["distance"]), road[:128], target, coordinates))
            # GCJ02折线不是WGS84轨迹匹配上下文；不逐定位外发转换，也不猜测反转换。
            return WalkingRoute("amap", points[0], points[1], float(path["distance"]), float(path["duration"]), tuple(steps))
        except (KeyError, TypeError, ValueError, AttributeError):
            raise IdentityError("MAP_UNAVAILABLE", "步行路线数据不完整或超出支持范围，请更换起终点", retryable=True) from None


class UnavailableWalking:
    name = "disabled"
    available = False

    def search(self, keywords, city):
        raise IdentityError("MAP_UNAVAILABLE", "路线服务未启用，请联系维护者配置地图")

    def walking(self, origin, destination):
        return self.search("", "")


class DemoWalking:
    """只可由本机入口显式注入；不作为高德失败时的降级路线。"""
    name = "demo"
    available = True

    def search(self, keywords, city):
        return (Place("demo-start", "演示起点（不是实际地点）", "仅供协议联调", GeoPoint(116.4, 39.9), provider="demo"),
                Place("demo-end", "演示终点（不是实际地点）", "仅供协议联调", GeoPoint(116.401, 39.901), provider="demo"))

    def walking(self, origin, destination):
        if origin.coordinate_system != "gcj02" or destination.coordinate_system != "gcj02":
            raise IdentityError("MAP_UNAVAILABLE", "演示模式不提供实际坐标转换")
        return WalkingRoute("demo", origin, destination, 150, 120, (
            WalkingStep("演示步骤一：模拟前往演示路口，请勿用于实际出行", 70),
            WalkingStep("演示步骤二：模拟前往演示终点，请勿用于实际出行", 80)))
