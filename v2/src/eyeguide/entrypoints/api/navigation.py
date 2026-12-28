"""P5业务接口：仅本人/有效设备可访问，不将位置或路线拼进日志URL。"""

from dataclasses import asdict
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query

from eyeguide.contracts.navigation import (CurrentNavigation, MapPlace, NavigationStatus, NavigationView,
    PlaceResults, PlaceSearch, PlanWalkingRoute, RouteRevision, AutomaticProgressChoice, ProgressFix, ProgressUpdate)
from eyeguide.domain.identity import IdentityError, VerifiedIdentity


def build_navigation_router(navigation, identity_service, current_identity, instances, clock):
    router = APIRouter(prefix="/api/v2/navigation", tags=["navigation"])

    def valid_identity(identity):
        if identity.expires_at is not None and clock.wall_ms()/1000 >= identity.expires_at:
            raise IdentityError("AUTH_EXPIRED", "访问令牌已过期")
        instances.ensure_available()

    def valid_device(identity, device_id):
        valid_identity(identity)
        return identity_service.require_active_device(identity, device_id)

    def owned(identity, route_id):
        user = identity_service.current_user(identity)
        record = navigation.get(user.user_id, route_id)
        valid_device(identity, record.device_id)
        return user, record

    @router.get("/status", response_model=NavigationStatus)
    def status(identity: VerifiedIdentity = Depends(current_identity)):
        identity_service.current_user(identity)
        provider = navigation.provider
        return NavigationStatus(provider=provider.name, configured=provider.available, is_demo=provider.name == "demo",
            detail="demo" if provider.name == "demo" else "disabled" if provider.name == "disabled" else
                   "configured_not_verified" if provider.available else "key_missing")

    @router.post("/places/search", response_model=PlaceResults)
    def search(body: PlaceSearch, identity: VerifiedIdentity = Depends(current_identity)):
        user = identity_service.current_user(identity)
        places = navigation.search(user.user_id, body.keywords, body.city)
        # IO之后复核账户；不把旧身份的迟到检索结果交给已撤销账户。
        valid_identity(identity)
        identity_service.current_user(identity)
        return PlaceResults(provider=navigation.provider.name, is_demo=navigation.provider.name == "demo",
                            items=[MapPlace(**asdict(place)) for place in places])

    @router.get("/current", response_model=CurrentNavigation)
    def current(device_id: UUID = Query(), identity: VerifiedIdentity = Depends(current_identity)):
        device = valid_device(identity, device_id)
        record = navigation.current(device.user_id, device_id)
        return CurrentNavigation(route=navigation.view(record) if record else None)

    @router.post("/routes", response_model=NavigationView, status_code=201)
    def plan(body: PlanWalkingRoute, idempotency_key: UUID = Header(alias="Idempotency-Key"),
             identity: VerifiedIdentity = Depends(current_identity)):
        device = valid_device(identity, body.device_id)
        record = navigation.plan(device.user_id, body, idempotency_key, lambda: valid_device(identity, body.device_id))
        return navigation.view(record)

    @router.get("/routes/{route_id}", response_model=NavigationView)
    def get_route(route_id: UUID, identity: VerifiedIdentity = Depends(current_identity)):
        _, record = owned(identity, route_id)
        return navigation.view(record)

    def action(route_id, body, identity, name):
        user, _ = owned(identity, route_id)
        return navigation.view(navigation.action(user.user_id, route_id, name, body.expected_revision if body else None))

    @router.post("/routes/{route_id}/confirm", response_model=NavigationView)
    def confirm(route_id: UUID, body: RouteRevision, identity: VerifiedIdentity = Depends(current_identity)):
        return action(route_id, body, identity, "confirm")

    @router.post("/routes/{route_id}/advance", response_model=NavigationView)
    def advance(route_id: UUID, body: RouteRevision, identity: VerifiedIdentity = Depends(current_identity)):
        return action(route_id, body, identity, "advance")

    @router.post("/routes/{route_id}/repeat", response_model=NavigationView)
    def repeat(route_id: UUID, body: RouteRevision, identity: VerifiedIdentity = Depends(current_identity)):
        return action(route_id, body, identity, "repeat")

    @router.post("/routes/{route_id}/end", response_model=NavigationView)
    def end(route_id: UUID, identity: VerifiedIdentity = Depends(current_identity)):
        return action(route_id, None, identity, "end")

    @router.post("/routes/{route_id}/automatic-progress", response_model=NavigationView)
    def automatic_progress(route_id: UUID, body: AutomaticProgressChoice, identity: VerifiedIdentity = Depends(current_identity)):
        user, _ = owned(identity, route_id)
        return navigation.view(navigation.choose_automatic(user.user_id, route_id, body))

    @router.post("/routes/{route_id}/position", response_model=ProgressUpdate)
    def position(route_id: UUID, body: ProgressFix, identity: VerifiedIdentity = Depends(current_identity)):
        user, _ = owned(identity, route_id)
        return navigation.observe_progress(user.user_id, route_id, body)

    return router
