"""已鉴权 V2 接口与应用生命周期；和旧本地 Fake API 分开启动。"""

import asyncio
from dataclasses import asdict
import os
from functools import partial
from contextlib import asynccontextmanager
from uuid import UUID, uuid4

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.exc import SQLAlchemyError

from eyeguide.adapters.access_tokens import JwtAccessTokenVerifier
from eyeguide.adapters.fake import FakeVisionPipeline, SystemClock
from eyeguide.adapters.identity_store import IdentityDatabase
from eyeguide.application.identity_service import IdentityService
from eyeguide.application.session_service import SessionService
from eyeguide.application.session_lifetime import SessionLifetime, SessionLifetimePolicy
from eyeguide.application.runtime_instance import InstanceLeasePolicy, RuntimeInstanceService
from eyeguide.entrypoints.api.vision_config import VisionConfig, build_worker_pipeline
from eyeguide.domain.risk_policy import HazardPostProcessor
from eyeguide.contracts.models import (
    ApiError,
    SessionLimits,
    DeviceView,
    ErrorResponse,
    RegisterDevice,
    SettingsUpdate,
    SettingsValues,
    SettingsView,
    UserView,
)
from eyeguide.domain.identity import IdentityError, InstanceOwnershipError, VerifiedIdentity
from eyeguide.entrypoints.api.service_config import ServiceConfig
from eyeguide.entrypoints.api.v2_sessions import DEFAULT_LIMITS, build_v2_session_router
from eyeguide.ports.identity import TokenVerifier
from eyeguide.ports.clock import Clock
from eyeguide.runtime.connection_lease import ConnectionPolicy
from eyeguide.runtime.connection_admission import ResourceBudget, ResourceLimits
from eyeguide.runtime.session_manager import SessionManager
from eyeguide.runtime.session_finalizers import SessionFinalizers
from eyeguide.runtime.inference_worker import ProcessVisionWorker, WorkerPolicy
from eyeguide.runtime.diagnostics import RuntimeDiagnostics, publish_snapshots
from eyeguide.entrypoints.api.navigation_config import build_navigation_service
from eyeguide.entrypoints.api.navigation import build_navigation_router


def create_app(
    database: IdentityDatabase | None = None,
    verifier: TokenVerifier | None = None,
    session_manager: SessionManager | None = None,
    *,
    clock: Clock | None = None,
    session_limits: SessionLimits | None = None,
    connection_policy: ConnectionPolicy | None = None,
    resource_limits: ResourceLimits | None = None,
    session_lifetime_policy: SessionLifetimePolicy | None = None,
    instance_policy: InstanceLeasePolicy | None = None,
    vision_config: VisionConfig | None = None,
    diagnostics_path=None,
    navigation_service=None,
) -> FastAPI:
    """通过 --factory 启动；测试必须显式注入数据库与验证器，不能靠环境绕过鉴权。"""
    owns_database = database is None
    instance_clock = clock
    if database is None or verifier is None:
        config = ServiceConfig.from_environment()
        database = database or IdentityDatabase(config.database_url)
        verifier = verifier or JwtAccessTokenVerifier(config.issuer, config.audience, config.jwks_url, ca_file=config.oidc_ca_file)
    service = IdentityService(database)
    clock = clock or SystemClock()
    navigation = navigation_service or build_navigation_service(clock)
    resources = ResourceBudget(resource_limits or ResourceLimits())
    if session_manager is None:
        vision = vision_config or VisionConfig.from_environment()
        if vision.backend == "fake":
            session_manager = SessionManager(FakeVisionPipeline, clock)
        else:
            effective_limits = session_limits or DEFAULT_LIMITS
            worker = ProcessVisionWorker(partial(build_worker_pipeline, vision), WorkerPolicy.from_environment(
                max_sessions=(resource_limits or ResourceLimits()).max_connections,
                max_frame_bytes=effective_limits.max_frame_bytes),
                backend="real" if vision.backend in ("yolo", "blind-road", "depth") else "fake")
            session_manager = SessionManager(None, clock, inference_worker=worker,
                post_processor_factory=(lambda: HazardPostProcessor(clock, fusion=vision.fusion))
                if vision.backend in ("yolo", "blind-road", "depth") else None)
    manager = session_manager
    diagnostics = RuntimeDiagnostics()
    manager.diagnostics = diagnostics
    inference_worker = manager.inference_worker
    if inference_worker is not None:
        inference_worker.diagnostics = diagnostics
    session_service = SessionService(clock)
    finalizers = SessionFinalizers(diagnostics)
    lifetime = SessionLifetime(database, clock, session_lifetime_policy or SessionLifetimePolicy())
    instances = RuntimeInstanceService(database, instance_policy or InstanceLeasePolicy.from_environment(), instance_clock)
    shutdown_handlers = []
    bearer = HTTPBearer(auto_error=False, scheme_name="accessToken")

    async def sweep_expired():
        task = asyncio.create_task(asyncio.to_thread(lifetime.expire_all), name="session-expiry")
        finalizers.track(task)
        return await asyncio.shield(task)

    async def sweep_loop():
        while True:
            await asyncio.sleep(lifetime.policy.sweep_interval_seconds)
            try:
                await sweep_expired()
            except SQLAlchemyError:
                # 后台任务登记已记录脱敏失败；后续周期重试，接口自身仍执行期限检查。
                pass
            navigation.expire()

    async def renew_loop():
        while True:
            await asyncio.sleep(instances.policy.renew_interval_seconds)
            task = asyncio.create_task(asyncio.to_thread(instances.renew), name="instance-renewal")
            finalizers.track(task)
            try:
                await asyncio.shield(task)
            except InstanceOwnershipError:
                return
            except SQLAlchemyError:
                # 无法确认时业务入口仍会拒绝；只在租约仍有效时允许后续续租重试。
                pass

    @asynccontextmanager
    async def service_lifespan(app: FastAPI):
        sweeper = None
        renewer = None
        try:
            # 不在 Web 启动时建表；迁移必须先由明确的管理命令执行。
            await asyncio.to_thread(database.assert_schema)
            await asyncio.to_thread(instances.start)
            renewer = asyncio.create_task(renew_loop(), name="instance-renewal-watch")
            await sweep_expired()
            sweeper = asyncio.create_task(sweep_loop(), name="session-expiry-watch")
            if inference_worker is not None:
                await inference_worker.start()
            yield
        finally:
            instances.closing = True
            navigation.close()
            if sweeper is not None:
                sweeper.cancel()
                await asyncio.gather(sweeper, return_exceptions=True)
            try:
                try:
                    for handler in shutdown_handlers:
                        await handler()
                finally:
                    if inference_worker is not None:
                        # 会话已请求停止；确认工作器退出后，再让最终摘要与占用收尾。
                        await inference_worker.close()
                # 收尾期间继续续租，避免正常关闭过程中的旧实例被误认失效。
                await finalizers.drain()
            finally:
                if renewer is not None:
                    renewer.cancel()
                    await asyncio.gather(renewer, return_exceptions=True)
                await finalizers.drain()
            await asyncio.to_thread(instances.close)
            if owns_database:
                database.close()

    def readiness():
        try:
            instances.ensure_available()
        except SQLAlchemyError:
            return {"ready": False, "reason": "storage_unavailable"}
        except IdentityError:
            return {"ready": False, "reason": "instance_unavailable"}
        ready = inference_worker is None or inference_worker.is_ready
        return {"ready": ready, "reason": "ready" if ready else "model_unavailable"}

    async def diagnostic_snapshot():
        summary = diagnostics.snapshot()
        # 周期快照不探测数据库，以免故障库拖住诊断/关闭；就绪必须另查 /readyz。
        summary["service"] = {"closing": instances.closing,
            "ready": False if instances.closing else None, "readiness_probe": "/readyz"}
        summary["sessions"] = manager.diagnostic_snapshot()
        counts = summary["counters"]
        summary["resources"] = {"open_streams": max(0, counts["connections_opened"] - counts["connections_closed"]),
            "connection_claims": resources.connections.active_count, "image_validations": resources.images.active_count,
            "limits": asdict(resources.limits)}
        summary["worker"] = inference_worker.diagnostic_snapshot() if inference_worker else {
            "ready": True, "state": "inline_fake", "backend": "fake", "restarts": 0}
        summary["finalizers"] = {"pending": finalizers.pending_count, "failures": finalizers.failures}
        return summary

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        path = diagnostics_path or os.environ.get("EYEGUIDE_DIAGNOSTICS_FILE") or None
        async with publish_snapshots(path, diagnostic_snapshot, diagnostics):
            async with service_lifespan(app):
                yield

    errors = {status: {"model": ErrorResponse} for status in (400, 401, 403, 404, 409, 503)}
    # 通配 4XX 避免框架自动文档额外宣称默认 422，而实际校验错误统一返回 400。
    errors["4XX"] = {"model": ErrorResponse}
    app = FastAPI(title="EyeGuide authenticated API", version="2.0.0", lifespan=lifespan, responses=errors)
    app.state.session_finalizers = finalizers
    app.state.resource_budget = resources
    app.state.session_lifetime = lifetime
    app.state.runtime_instance = instances
    app.state.inference_worker = inference_worker
    app.state.session_manager = manager
    app.state.diagnostics = diagnostics
    app.state.diagnostic_snapshot = diagnostic_snapshot
    app.state.navigation_service = navigation

    @app.get("/healthz", include_in_schema=False)
    def health_status():
        return {"alive": True}

    @app.get("/readyz", include_in_schema=False)
    def ready_status():
        status = readiness()
        return JSONResponse({**status, "inference": inference_worker.detail if inference_worker else "fake"},
                            status_code=200 if status["ready"] else 503)

    def error_response(request: Request, status: int, code: str, message: str, retryable: bool = False,
                       *, diagnostic_code=None) -> JSONResponse:
        body = ErrorResponse(error=ApiError(
            code=code, message=message, retryable=retryable, request_id=uuid4()
        ))
        diagnostics.error(diagnostic_code or code, "storage" if diagnostic_code == "STORAGE_UNAVAILABLE" else "http",
                          request_id=body.error.request_id)
        headers = {"WWW-Authenticate": "Bearer"} if status == 401 else {"Retry-After": "1"} if status == 429 else None
        return JSONResponse(body.model_dump(mode="json"), status_code=status, headers=headers)

    @app.exception_handler(IdentityError)
    async def identity_error(request: Request, error: IdentityError) -> JSONResponse:
        status = {"AUTH_REQUIRED": 401, "AUTH_EXPIRED": 401, "FORBIDDEN": 403,
                  "DEVICE_REVOKED": 403, "NOT_FOUND": 404, "REVISION_CONFLICT": 409,
                  "SESSION_CLOSED": 409, "CONNECTION_CONFLICT": 409,
                  "IDEMPOTENCY_CONFLICT": 409, "BAD_MESSAGE": 400}.get(
                      error.code, 503 if error.retryable else 500
                  )
        status = {"BUSY": 429, "MAP_UNAVAILABLE": 503, "LOCATION_UNAVAILABLE": 409, "ROUTE_EXPIRED": 409}.get(error.code, status)
        return error_response(request, status, error.code, error.message, error.retryable)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, error: RequestValidationError) -> JSONResponse:
        # 不反射错误对象的 input，避免把凭据、任意用户输入带入响应。
        return error_response(request, 400, "BAD_MESSAGE", "请求格式不符合协议")

    @app.exception_handler(SQLAlchemyError)
    async def storage_error(request: Request, error: SQLAlchemyError) -> JSONResponse:
        return error_response(request, 503, "INTERNAL_ERROR", "数据服务暂不可用", True,
                              diagnostic_code="STORAGE_UNAVAILABLE")

    def current_identity(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)) -> VerifiedIdentity:
        if credentials is None:
            raise IdentityError("AUTH_REQUIRED", "需要访问令牌")
        identity = verifier.verify(credentials.credentials)
        instances.ensure_available()
        return identity

    @app.get("/api/v2/me", response_model=UserView)
    def me(identity: VerifiedIdentity = Depends(current_identity)) -> UserView:
        user = service.current_user(identity)
        return UserView(user_id=user.user_id, state=user.state)

    @app.post("/api/v2/devices", response_model=DeviceView)
    def register_device(body: RegisterDevice, identity: VerifiedIdentity = Depends(current_identity)) -> DeviceView:
        device = service.register_device(identity, body.installation_id, body.label, body.app_version)
        return DeviceView(device_id=device.device_id, user_id=device.user_id, state=device.state)

    @app.post("/api/v2/devices/{device_id}/revoke", response_model=DeviceView)
    def revoke_device(device_id: UUID, identity: VerifiedIdentity = Depends(current_identity)) -> DeviceView:
        device = service.revoke_device(identity, device_id)
        navigation.forget_device(device.user_id, device.device_id)
        return DeviceView(device_id=device.device_id, user_id=device.user_id, state=device.state)

    @app.get("/api/v2/settings", response_model=SettingsView)
    def get_settings(identity: VerifiedIdentity = Depends(current_identity)) -> SettingsView:
        user = service.current_user(identity)
        with database.transaction() as repository:
            record = repository.get_settings(user.user_id)
        if record is None:
            return SettingsView(
                schema_version=1,
                revision=0,
                values=SettingsValues(speech_enabled=True, speech_rate=1.0, reminder_detail="normal"),
            )
        return SettingsView(
            schema_version=1,
            revision=record.revision,
            values=SettingsValues(
                speech_enabled=record.speech_enabled,
                speech_rate=record.speech_rate,
                reminder_detail=record.reminder_detail,  # type: ignore[arg-type]
            ),
        )

    @app.put("/api/v2/settings", response_model=SettingsView)
    def put_settings(
        body: SettingsUpdate,
        identity: VerifiedIdentity = Depends(current_identity),
    ) -> SettingsView:
        user = service.current_user(identity)
        with database.transaction() as repository:
            record = repository.save_settings(
                user.user_id,
                body.expected_revision,
                body.values.speech_enabled,
                body.values.speech_rate,
                body.values.reminder_detail,
            )
        return SettingsView(
            schema_version=1,
            revision=record.revision,
            values=SettingsValues(
                speech_enabled=record.speech_enabled,
                speech_rate=record.speech_rate,
                reminder_detail=record.reminder_detail,  # type: ignore[arg-type]
            ),
        )

    app.include_router(
        build_v2_session_router(
            service, database, verifier, current_identity, manager, session_service, finalizers,
            clock=clock, limits=session_limits, policy=connection_policy,
            resources=resources,
            diagnostics=diagnostics,
            lifetime=lifetime,
            instances=instances, shutdown_handlers=shutdown_handlers,
        )
    )

    app.include_router(build_navigation_router(navigation, service, current_identity, instances, clock))
    return app
