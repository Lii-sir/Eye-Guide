"""2.0 协议已鉴权会话与实时帧流路由：复用 SessionRuntime 并持久化到 IdentityDatabase。"""

from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import json
import logging
from datetime import datetime, timezone
from dataclasses import dataclass
from typing import Any, Callable
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Header, Query, WebSocket, WebSocketDisconnect
from pydantic import ValidationError
from starlette.websockets import WebSocketState
from sqlalchemy.exc import SQLAlchemyError

from eyeguide.adapters.identity_models import AssistSessionRecord
from eyeguide.adapters.identity_store import IdentityDatabase
from eyeguide.adapters.frame_validation import validate_jpeg
from eyeguide.application.identity_service import IdentityService
from eyeguide.application.session_service import SessionService
from eyeguide.application.session_lifetime import SessionLifetime
from eyeguide.application.runtime_instance import RuntimeInstanceService
from eyeguide.contracts.models import (
    ApiError,
    Capabilities,
    ClientMessage,
    CreateSession,
    EndReason,
    ErrorMessage,
    FrameAccepted,
    FrameDropped,
    FrameMessage,
    PingMessage,
    PongMessage,
    ReadyMessage,
    SessionLimits,
    SessionPage,
    SessionSummary,
    SessionView,
    StopMessage,
    StopSession,
    StoppedMessage,
)
from eyeguide.domain.identity import IdentityError, InstanceOwnershipError, User, VerifiedIdentity
from eyeguide.domain.session import FrameJob, FrameOutput
from eyeguide.entrypoints.frame_presenter import frame_result_message
from eyeguide.entrypoints.api.incoming_message import deny_model_unavailable
from eyeguide.ports.identity import TokenVerifier
from eyeguide.ports.clock import Clock
from eyeguide.runtime.connection_lease import ConnectionLease, ConnectionPolicy
from eyeguide.runtime.connection_admission import MessageAdmission, ResourceBudget
from eyeguide.entrypoints.api.incoming_message import IncomingMessageError, deny_connection_busy, read_client_message
from eyeguide.runtime.session_manager import SessionManager
from eyeguide.runtime.session_runtime import SessionRuntime
from eyeguide.runtime.session_finalizers import SessionFinalizers


DEFAULT_LIMITS = SessionLimits(
    max_frame_bytes=1_500_000,
    max_width=1920,
    max_height=1080,
    max_pixels=1920 * 1080,
    upload_fps_limit=5.0,
    result_ttl_ms=500.0,
    heartbeat_interval_ms=5_000.0,
    idle_timeout_ms=15_000.0,
)
_STOP_RECEIVING = object()
logger = logging.getLogger(__name__)


@dataclass
class LiveSession:
    user_id: UUID
    session_id: UUID
    connection_id: UUID
    runtime: SessionRuntime
    stop_event: asyncio.Event
    end_reason: EndReason | None = None
    completion: asyncio.Task | None = None
    failure: IdentityError | None = None
    close_code: int | None = None

    def request_stop(self, reason: EndReason) -> None:
        # 首个结束原因保留，随后断连或重复请求不能覆盖用户的停止意图。
        if self.end_reason is None:
            self.end_reason = reason
        self.stop_event.set()


async def _receive_or_stop(websocket: WebSocket, stop_event: asyncio.Event, max_bytes: int) -> Any:
    """HTTP 停止也能唤醒正在等待客户端消息的连接，避免遗留空闲流。"""
    receiver = asyncio.create_task(read_client_message(websocket, max_bytes))
    stopper = asyncio.create_task(stop_event.wait())
    try:
        await asyncio.wait((receiver, stopper), return_when=asyncio.FIRST_COMPLETED)
        if stop_event.is_set():
            return _STOP_RECEIVING
        return receiver.result()
    finally:
        for task in (receiver, stopper):
            if not task.done():
                task.cancel()
        await asyncio.gather(receiver, stopper, return_exceptions=True)


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _to_session_view(record: AssistSessionRecord) -> SessionView:
    summary = None
    if record.state in ("ended", "interrupted"):
        summary = SessionSummary(
            frames_received=record.frames_received,
            frames_processed=record.frames_processed,
            frames_dropped=record.frames_dropped,
        )
    return SessionView(
        session_id=record.id,
        device_id=record.device_id,
        state=record.state,  # type: ignore[arg-type]
        started_at=_as_utc(record.started_at),  # type: ignore[arg-type]
        ended_at=_as_utc(record.ended_at),
        end_reason=record.end_reason,  # type: ignore[arg-type]
        summary=summary,
    )


def _decode_jpeg_b64(raw: str, max_bytes: int) -> bytes:
    if len(raw) > max_bytes * 4 // 3 + 8:
        raise ValueError("FRAME_TOO_LARGE")
    try:
        data = base64.b64decode(raw, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise ValueError("BAD_FRAME") from exc
    if not data:
        raise ValueError("BAD_FRAME")
    if len(data) > max_bytes:
        raise ValueError("FRAME_TOO_LARGE")
    return data


def _extract_bearer_token(websocket: WebSocket) -> str | None:
    auth = websocket.headers.get("authorization")
    if not auth:
        return None
    parts = auth.split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
        return None
    return parts[1].strip()


def build_v2_session_router(
    identity_service: IdentityService,
    database: IdentityDatabase,
    verifier: TokenVerifier,
    current_identity: Callable[..., VerifiedIdentity],
    session_manager: SessionManager,
    session_service: SessionService,
    finalizers: SessionFinalizers,
    *,
    clock: Clock,
    resources: ResourceBudget,
    diagnostics,
    lifetime: SessionLifetime,
    instances: RuntimeInstanceService,
    shutdown_handlers: list,
    limits: SessionLimits | None = None,
    policy: ConnectionPolicy | None = None,
) -> APIRouter:
    """装配 2.0 会话 HTTP 与 WebSocket 路由，会话元数据持久化到关系数据库。"""
    router = APIRouter()
    limits = limits or DEFAULT_LIMITS
    policy = policy or ConnectionPolicy()
    active_runtimes: dict[UUID, LiveSession] = {}
    slots = resources.connections

    def _require_owned_session(user_id: UUID, session_id: UUID) -> AssistSessionRecord:
        """在接触运行时前验证归属；不存在和属于他人的会话统一视为未找到。"""
        with database.transaction() as repository:
            lifetime.expire(repository, user_id)
            record = repository.get_assist_session(user_id, session_id)
        if record is None:
            raise IdentityError("NOT_FOUND", "未找到会话")
        return record

    def _mark_stopping(user_id: UUID, session_id: UUID) -> AssistSessionRecord:
        with database.transaction() as repository:
            record = repository.mark_assist_session_stopping(
                user_id, session_id, instance_id=instances.instance_id, instance_now=instances.write_time())
        if record is None:
            raise IdentityError("NOT_FOUND", "未找到会话")
        return record

    def _finish_persisted(
        user_id: UUID,
        session_id: UUID,
        reason: EndReason,
        runtime: SessionRuntime | None,
    ) -> AssistSessionRecord:
        state = "ended" if reason in ("user_stop", "app_background", "screen_locked") else "interrupted"
        frames_received = runtime.frames_received if runtime is not None else 0
        frames_processed = runtime.frames_processed if runtime is not None else 0
        frames_dropped = runtime.dropped_pending_frames if runtime is not None else 0
        with database.transaction() as repository:
            record = repository.finish_assist_session(
                user_id,
                session_id,
                state,
                reason,
                frames_received,
                frames_processed,
                frames_dropped,
                ended_at=lifetime.now(),
                instance_id=instances.instance_id, instance_now=instances.write_time(),
            )
        if record is None:
            raise IdentityError("NOT_FOUND", "未找到会话")
        return record

    def _ensure_completion(binding: LiveSession) -> asyncio.Task:
        if binding.completion is not None:
            if not binding.completion.done():
                return binding.completion
            if not binding.completion.cancelled() and binding.completion.exception() is None:
                return binding.completion

        async def complete() -> AssistSessionRecord:
            await binding.runtime.wait_stopped()
            try:
                record = await asyncio.to_thread(
                    _finish_persisted, binding.user_id, binding.session_id,
                    binding.end_reason or "connection_lost", binding.runtime,
                )
            except InstanceOwnershipError:
                # 旧实例不能再写摘要；实际执行已结束后，仍须释放本进程的占用。
                if active_runtimes.get(binding.session_id) is binding:
                    active_runtimes.pop(binding.session_id)
                slots.release(binding.session_id, binding.connection_id)
                raise
            # 必须在最终摘要落库后才移除连接绑定，失败时允许后续停止请求重试保存。
            if active_runtimes.get(binding.session_id) is binding:
                active_runtimes.pop(binding.session_id)
            slots.release(binding.session_id, binding.connection_id)
            return record

        binding.completion = asyncio.create_task(complete(), name=f"session-finalize-{binding.connection_id}")
        finalizers.track(binding.completion)
        return binding.completion

    async def _stop_live(binding: LiveSession, reason: EndReason) -> AssistSessionRecord:
        binding.request_stop(reason)
        try:
            stopped = await binding.runtime.stop()
        except asyncio.CancelledError:
            # 请求方消失不代表模型停止，收尾仍由应用生命周期管理。
            _ensure_completion(binding)
            raise
        if stopped:
            return await asyncio.shield(_ensure_completion(binding))
        try:
            return await asyncio.to_thread(_mark_stopping, binding.user_id, binding.session_id)
        finally:
            # 即使写 stopping 失败，也要保留实际执行完成后的收尾机会。
            _ensure_completion(binding)

    async def shutdown_streams() -> None:
        for binding in list(active_runtimes.values()):
            try:
                await _stop_live(binding, "server_shutdown")
            except (IdentityError, SQLAlchemyError):
                # 收尾任务保留真实失败；已失去所有权的实例不能覆盖恢复结果。
                pass

    shutdown_handlers.append(shutdown_streams)

    def _create_session(body: CreateSession, identity: VerifiedIdentity, key: UUID) -> SessionView:
        fingerprint = hashlib.sha256(json.dumps(
            body.model_dump(mode="json"), sort_keys=True, separators=(",", ":")
        ).encode("utf-8")).hexdigest()
        # 用户锁、设备验证与幂等写入保持同一事务，避免撤销或并发重试穿过检查窗口。
        with database.transaction() as repository:
            user = repository.get_or_create_user(identity)
            if user.state != "active":
                raise IdentityError("FORBIDDEN", "账户已停用")
            device = repository.get_owned_device(user.user_id, body.device_id)
            if device is None:
                raise IdentityError("NOT_FOUND", "未找到设备")
            if device.state == "revoked":
                raise IdentityError("DEVICE_REVOKED", "设备已撤销")
            lifetime.expire(repository, user.user_id)
            record = repository.create_session_idempotently(user.user_id, device.device_id, key, fingerprint,
                                                          now=lifetime.now())
        return _to_session_view(record)

    @router.post("/api/v2/assist-sessions", response_model=SessionView, status_code=201)
    def create_session(
        body: CreateSession,
        idempotency_key: UUID = Header(alias="Idempotency-Key"),
        identity: VerifiedIdentity = Depends(current_identity),
    ) -> SessionView:
        return _create_session(body, identity, idempotency_key)

    @router.post("/api/v2/sessions", response_model=SessionView, include_in_schema=False)
    def create_legacy_session(
        body: CreateSession,
        idempotency_key: UUID | None = Header(default=None, alias="Idempotency-Key"),
        identity: VerifiedIdentity = Depends(current_identity),
    ) -> SessionView:
        # 旧客户端未传键时保留每次新建的行为；新客户端必须使用正式路径并传键。
        return _create_session(body, identity, idempotency_key or uuid4())

    @router.get("/api/v2/sessions", response_model=SessionPage, include_in_schema=False)
    @router.get("/api/v2/assist-sessions", response_model=SessionPage)
    def list_sessions(
        limit: int = Query(default=20, ge=1, le=100),
        cursor: UUID | None = Query(default=None),
        identity: VerifiedIdentity = Depends(current_identity),
    ) -> SessionPage:
        user = identity_service.current_user(identity)
        with database.transaction() as repository:
            lifetime.expire(repository, user.user_id)
            records = repository.list_assist_sessions(user.user_id, limit=limit + 1, cursor=cursor)
        page = records[:limit]
        next_cursor = str(page[-1].id) if len(records) > limit else None
        return SessionPage(items=[_to_session_view(item) for item in page], next_cursor=next_cursor)

    @router.get("/api/v2/sessions/{session_id}", response_model=SessionView, include_in_schema=False)
    @router.get("/api/v2/assist-sessions/{session_id}", response_model=SessionView)
    def get_session(
        session_id: UUID,
        identity: VerifiedIdentity = Depends(current_identity),
    ) -> SessionView:
        user = identity_service.current_user(identity)
        record = _require_owned_session(user.user_id, session_id)
        return _to_session_view(record)

    @router.post("/api/v2/sessions/{session_id}/stop", response_model=SessionView, include_in_schema=False)
    @router.post("/api/v2/assist-sessions/{session_id}/stop", response_model=SessionView)
    async def stop_session(
        session_id: UUID,
        body: StopSession,
        identity: VerifiedIdentity = Depends(current_identity),
    ) -> SessionView:
        user = await asyncio.to_thread(identity_service.current_user, identity)
        # 归属校验和数据读取失败都必须发生在 stop 之前；仅在写回时校验已经太迟。
        owned = await asyncio.to_thread(_require_owned_session, user.user_id, session_id)
        if owned.state in ("active", "stopping") and owned.runtime_instance_id != instances.instance_id:
            raise InstanceOwnershipError("会话由其他实例运行", "CONNECTION_CONFLICT")
        active = active_runtimes.get(session_id)
        if active is not None:
            record = await _stop_live(active, body.reason)
        else:
            record = await asyncio.to_thread(_finish_persisted, user.user_id, session_id, body.reason, None)
        return _to_session_view(record)

    @router.websocket("/api/v2/sessions/{session_id}/stream")
    @router.websocket("/api/v2/assist-sessions/{session_id}/stream")
    async def session_stream(websocket: WebSocket, session_id: UUID) -> None:
        token = _extract_bearer_token(websocket)
        if token is None:
            diagnostics.error("AUTH_REQUIRED", "stream")
            await websocket.close(code=1008)
            return
        try:
            identity = await asyncio.to_thread(verifier.verify, token)
            await asyncio.to_thread(instances.ensure_available)
            user = await asyncio.to_thread(identity_service.current_user, identity)
            record = await asyncio.to_thread(_require_owned_session, user.user_id, session_id)
            await asyncio.to_thread(identity_service.require_active_device, identity, record.device_id)
        except IdentityError as error:
            diagnostics.error(error.code, "stream")
            await websocket.close(code=1008)
            return
        except SQLAlchemyError:
            diagnostics.error("STORAGE_UNAVAILABLE", "storage")
            await websocket.close(code=1013)
            return

        if record.state in ("stopping", "ended", "interrupted"):
            diagnostics.error("SESSION_CLOSED", "stream", session_id=session_id)
            await websocket.close(code=1008)
            return

        worker = session_manager.inference_worker
        if worker is not None and not worker.is_ready:
            diagnostics.error("MODEL_UNAVAILABLE", "stream", session_id=session_id)
            worker.request_recovery()
            await deny_model_unavailable(websocket, worker.detail)
            return
        try:
            claim_id = slots.claim(session_id, user.user_id)
        except IdentityError:
            diagnostics.error("CONNECTION_QUOTA", "admission", session_id=session_id)
            await deny_connection_busy(websocket)
            return
        if claim_id is None:
            diagnostics.error("CONNECTION_CONFLICT", "admission", session_id=session_id)
            await websocket.close(code=1008, reason="CONNECTION_CONFLICT")
            return
        try:
            await serve_claimed_stream(websocket, session_id, token, identity, user, record, claim_id)
        except SQLAlchemyError:
            diagnostics.error("STORAGE_UNAVAILABLE", "storage", session_id=session_id, connection_id=claim_id)
            if (websocket.client_state != WebSocketState.DISCONNECTED
                    and websocket.application_state != WebSocketState.DISCONNECTED):
                try:
                    await asyncio.wait_for(websocket.close(code=1013), policy.send_timeout_seconds)
                except (asyncio.TimeoutError, RuntimeError, WebSocketDisconnect):
                    pass
        finally:
            if getattr(websocket.state, "diagnostics_connected", False):
                diagnostics.inc("connections_closed")
            binding = active_runtimes.get(session_id)
            # 未建立运行时的握手失败可立即释放；已建立的占用必须等真正收尾。
            if binding is None or binding.connection_id != claim_id:
                slots.release(session_id, claim_id)

    async def serve_claimed_stream(
        websocket: WebSocket, session_id: UUID, token: str, identity: VerifiedIdentity,
        user: User, record: AssistSessionRecord, connection_id: UUID,
    ) -> None:
        worker = session_manager.inference_worker
        worker_generation = worker.generation if worker is not None else None
        await asyncio.wait_for(websocket.accept(), policy.send_timeout_seconds)
        websocket.state.diagnostics_connected = True
        diagnostics.inc("connections_opened")
        try:
            with database.transaction() as repository:
                now = lifetime.now()
                cutoff = lifetime.cutoff(now)
                # 先锁实例，再写会话；避免与停止/恢复事务形成相反的加锁顺序。
                active_record = repository.mark_assist_session_active(
                    user.user_id, session_id, created_after=cutoff,
                    instance_id=instances.instance_id, instance_now=instances.write_time())
                repository.expire_unconnected_sessions(cutoff, now, user.user_id)
        except InstanceOwnershipError:
            diagnostics.error("SESSION_CLOSED", "stream", session_id=session_id, connection_id=connection_id)
            await websocket.close(code=1001, reason="SESSION_CLOSED")
            return
        if active_record is None or active_record.state != "active":
            diagnostics.error("CONNECTION_CONFLICT", "stream", session_id=session_id, connection_id=connection_id)
            await websocket.close(code=1008, reason="CONNECTION_CONFLICT")
            return

        send_lock = asyncio.Lock()
        connected = True
        stop_event = asyncio.Event()

        async def send_dict(payload: dict[str, Any]):
            if not connected or (stop_event.is_set() and payload.get("type") != "session.stopped"):
                return False
            if (payload.get("type") in ("frame.result", "session.ready")
                    or payload.get("error", {}).get("code") == "MODEL_UNAVAILABLE"):
                # 初始化或推理期间可能失去租约，迟到结果和模型错误同样须复核。
                try:
                    await lease.check()
                except IdentityError as error:
                    reject(error)
                    return False
            async with send_lock:
                if connected and (not stop_event.is_set() or payload.get("type") == "session.stopped"):
                    try:
                        await asyncio.wait_for(websocket.send_json(payload), policy.send_timeout_seconds)
                    except Exception as error:
                        if payload.get("type") != "frame.result":
                            diagnostics.error("SEND_TIMEOUT" if isinstance(error, (TimeoutError, asyncio.TimeoutError)) else "SEND_FAILED", "send",
                                              session_id=session_id, connection_id=connection_id)
                        raise
                    if payload.get("type") == "error":
                        diagnostics.error(payload["error"]["code"], "stream", request_id=payload["error"]["request_id"],
                                          session_id=session_id, connection_id=connection_id)
                    return True
            return False

        def format_result(output: FrameOutput) -> dict[str, Any]:
            return frame_result_message(output, session_id, connection_id).model_dump(mode="json")

        def format_error(job: FrameJob, exc: Exception) -> dict[str, Any]:
            msg = ErrorMessage(
                type="error",
                protocol_version="2.0",
                session_id=session_id,
                connection_id=connection_id,
                seq=job.seq,
                error=ApiError(
                    code="MODEL_UNAVAILABLE",
                    message="帧分析暂时不可用",
                    retryable=True,
                    request_id=uuid4(),
                ),
            )
            return msg.model_dump(mode="json")

        try:
            runtime = session_manager.create(
                str(session_id), send_dict, format_result=format_result, format_error=format_error,
                user_id=str(user.user_id), result_ttl_ms=limits.result_ttl_ms,
            )
        except Exception as error:
            diagnostics.error("MODEL_UNAVAILABLE", "runtime", session_id=session_id, connection_id=connection_id)
            logger.error("会话运行时初始化失败：%s", type(error).__name__)
            await asyncio.to_thread(_finish_persisted, user.user_id, session_id, "connection_lost", None)
            await websocket.close(code=1011, reason="MODEL_UNAVAILABLE")
            return
        binding = LiveSession(user.user_id, session_id, connection_id, runtime, stop_event)
        active_runtimes[session_id] = binding

        def validate_connection() -> None:
            instances.validate_session(user.user_id, session_id)
            verified = verifier.verify(token)
            if (verified.issuer, verified.subject) != (identity.issuer, identity.subject):
                raise IdentityError("AUTH_REQUIRED", "连接身份已改变")
            device = identity_service.check_connected_device(verified, record.device_id)
            if device.user_id != user.user_id:
                raise IdentityError("FORBIDDEN", "连接归属已失效")
            if worker is not None and (not worker.is_ready or worker.generation != worker_generation):
                # 工作器即使已快速恢复，旧连接也不能继承新代次；先通知并结束，再建立新会话。
                raise IdentityError("MODEL_UNAVAILABLE", "感知工作器中断或已更换，请等待模型就绪后重新开始辅助",
                    retryable=worker.detail in ("ready", "loading", "warming", "runtime_unavailable"))

        lease = ConnectionLease(clock, limits.idle_timeout_ms, identity.expires_at, validate_connection, policy)
        admission = MessageAdmission(clock, limits.upload_fps_limit)

        async def refuse(seq: int, error: IdentityError) -> None:
            await send_dict(ErrorMessage(
                type="error", protocol_version="2.0", session_id=session_id,
                connection_id=connection_id, seq=seq,
                error=ApiError(code=error.code, message=error.message,
                               retryable=error.retryable, request_id=uuid4()),
            ).model_dump(mode="json"))

        async def check_image(data: bytes, width: int, height: int, ticket: UUID) -> IdentityError | None:
            try:
                await asyncio.to_thread(validate_jpeg, data, width, height,
                                        limits.max_width, limits.max_height, limits.max_pixels)
                return None
            except IdentityError as error:
                return error
            finally:
                # 绑定本任务的票据；超时或客户端离开不能提前释放仍在执行的检查。
                resources.images.release(ticket)

        def reject(error: IdentityError, close_code: int | None = None) -> None:
            if stop_event.is_set():
                return
            diagnostics.error(error.code, "connection", session_id=session_id, connection_id=connection_id)
            binding.failure = error
            binding.close_code = close_code
            reason: EndReason = (
                "server_shutdown" if isinstance(error, InstanceOwnershipError) and instances.closing else
                "device_revoked" if error.code == "DEVICE_REVOKED" else
                "auth_expired" if error.code in ("AUTH_REQUIRED", "AUTH_EXPIRED", "FORBIDDEN") else
                "connection_lost"
            )
            binding.request_stop(reason)

        ready = ReadyMessage(
            type="session.ready",
            protocol_version="2.0",
            session_id=session_id,
            connection_id=connection_id,
            seq=0,
            limits=limits,
            capabilities=Capabilities(**runtime.capabilities_snapshot()),
        )
        end_reason: EndReason = "connection_lost"
        watcher: asyncio.Task | None = None
        try:
            await send_dict(ready.model_dump(mode="json"))
            watcher = asyncio.create_task(lease.watch(stop_event, reject), name=f"connection-lease-{connection_id}")
            while True:
                try:
                    raw_msg = await _receive_or_stop(websocket, stop_event, policy.max_message_bytes)
                except IncomingMessageError as error:
                    if error.close_code is not None:
                        reject(error, error.close_code)
                        break
                    await refuse(0, error)
                    continue
                if raw_msg is _STOP_RECEIVING:
                    break
                try:
                    parsed = ClientMessage.model_validate(raw_msg).root
                except ValidationError:
                    err = ErrorMessage(
                        type="error",
                        protocol_version="2.0",
                        session_id=session_id,
                        connection_id=connection_id,
                        seq=0,
                        error=ApiError(
                            code="BAD_MESSAGE",
                            message="消息不符合 2.0 协议",
                            retryable=False,
                            request_id=uuid4(),
                        ),
                    )
                    await send_dict(err.model_dump(mode="json"))
                    continue

                if parsed.session_id != session_id or parsed.connection_id != connection_id:
                    err = ErrorMessage(
                        type="error",
                        protocol_version="2.0",
                        session_id=session_id,
                        connection_id=connection_id,
                        seq=parsed.seq,
                        error=ApiError(
                            code="BAD_MESSAGE",
                            message="会话或连接标识不匹配",
                            retryable=False,
                            request_id=uuid4(),
                        ),
                    )
                    await send_dict(err.model_dump(mode="json"))
                    continue

                try:
                    admission.accept_sequence(parsed.seq)
                except IdentityError as error:
                    await refuse(parsed.seq, error)
                    continue
                if isinstance(parsed, FrameMessage) and not admission.allow_upload():
                    diagnostics.error("UPLOAD_RATE_LIMIT", "admission", session_id=session_id, connection_id=connection_id)
                    await refuse(parsed.seq, IdentityError("BUSY", "上传速率超限，请降低帧率", retryable=True))
                    continue

                try:
                    await lease.check()
                except IdentityError as error:
                    reject(error)
                    break

                if isinstance(parsed, PingMessage):
                    lease.touch()
                    pong = PongMessage(
                        type="pong",
                        protocol_version="2.0",
                        session_id=session_id,
                        connection_id=connection_id,
                        seq=parsed.seq,
                        nonce=parsed.nonce,
                        server_time=datetime.now(timezone.utc),
                    )
                    await send_dict(pong.model_dump(mode="json"))
                elif isinstance(parsed, FrameMessage):
                    if (
                        parsed.width > limits.max_width
                        or parsed.height > limits.max_height
                        or parsed.width * parsed.height > limits.max_pixels
                    ):
                        err = ErrorMessage(
                            type="error",
                            protocol_version="2.0",
                            session_id=session_id,
                            connection_id=connection_id,
                            seq=parsed.seq,
                            error=ApiError(
                                code="FRAME_TOO_LARGE",
                                message="图像分辨率超出限制",
                                retryable=False,
                                request_id=uuid4(),
                            ),
                        )
                        await send_dict(err.model_dump(mode="json"))
                        continue
                    ticket = resources.images.claim(user.user_id)
                    if ticket is None:
                        diagnostics.error("IMAGE_QUOTA", "admission", session_id=session_id, connection_id=connection_id)
                        await refuse(parsed.seq, IdentityError("BUSY", "图像校验资源配额已满", retryable=True))
                        continue
                    try:
                        image_bytes = _decode_jpeg_b64(parsed.image_jpeg_b64, limits.max_frame_bytes)
                    except ValueError as exc:
                        resources.images.release(ticket)
                        code = "FRAME_TOO_LARGE" if str(exc) == "FRAME_TOO_LARGE" else "BAD_FRAME"
                        err = ErrorMessage(
                            type="error",
                            protocol_version="2.0",
                            session_id=session_id,
                            connection_id=connection_id,
                            seq=parsed.seq,
                            error=ApiError(
                                code=code,
                                message="图像数据无效或超出大小限制",
                                retryable=False,
                                request_id=uuid4(),
                            ),
                        )
                        await send_dict(err.model_dump(mode="json"))
                        continue

                    check = asyncio.create_task(check_image(image_bytes, parsed.width, parsed.height, ticket),
                                                name=f"image-check-{parsed.frame_id}")
                    finalizers.track(check)
                    try:
                        image_error = await asyncio.wait_for(asyncio.shield(check), policy.image_validation_timeout_seconds)
                    except asyncio.TimeoutError:
                        diagnostics.error("IMAGE_VALIDATION_TIMEOUT", "image_validation", session_id=session_id,
                                          connection_id=connection_id)
                        await refuse(parsed.seq, IdentityError("BUSY", "图像校验超时，请稍后重试", retryable=True))
                        continue
                    except Exception:
                        await refuse(parsed.seq, IdentityError("INTERNAL_ERROR", "图像校验暂不可用", retryable=True))
                        continue
                    if image_error is not None:
                        await refuse(parsed.seq, image_error)
                        continue
                    if stop_event.is_set():
                        break
                    # 检查期间可能发生撤销或租约到期，不能以检查开始时的权限继续入帧。
                    try:
                        await lease.check()
                    except IdentityError as error:
                        reject(error)
                        break
                    lease.touch()
                    accepted = await session_service.submit_frame(
                        runtime,
                        str(parsed.frame_id),
                        parsed.seq,
                        parsed.captured_elapsed_ms,
                        image_bytes,
                    )
                    replaced_uuid = UUID(accepted.replaced.frame_id) if accepted.replaced is not None else None
                    acc_msg = FrameAccepted(
                        type="frame.accepted",
                        protocol_version="2.0",
                        session_id=session_id,
                        connection_id=connection_id,
                        seq=parsed.seq,
                        frame_id=parsed.frame_id,
                        replaced_frame_id=replaced_uuid,
                    )
                    await send_dict(acc_msg.model_dump(mode="json"))
                    if replaced_uuid is not None:
                        drop_msg = FrameDropped(
                            type="frame.dropped",
                            protocol_version="2.0",
                            session_id=session_id,
                            connection_id=connection_id,
                            seq=accepted.replaced.seq,
                            frame_id=replaced_uuid,
                            reason="replaced_by_newer_frame",
                            replacement_frame_id=parsed.frame_id,
                        )
                        await send_dict(drop_msg.model_dump(mode="json"))
                    runtime.wake()
                elif isinstance(parsed, StopMessage):
                    end_reason = parsed.reason
                    # 快速停止须先完成持久化再回 ended；慢推理则先保存 stopping。
                    stopped_record = await _stop_live(binding, end_reason)
                    stop_msg = StoppedMessage(
                        type="session.stopped",
                        protocol_version="2.0",
                        session_id=session_id,
                        connection_id=connection_id,
                        seq=parsed.seq,
                        state="stopping" if stopped_record.state == "stopping" else "ended",
                    )
                    await send_dict(stop_msg.model_dump(mode="json"))
                    break
        except WebSocketDisconnect:
            if not stop_event.is_set():
                diagnostics.error("CONNECTION_LOST", "connection", session_id=session_id, connection_id=connection_id)
        finally:
            connected = False
            if watcher is not None:
                watcher.cancel()
                await asyncio.gather(watcher, return_exceptions=True)
            try:
                if binding.failure is not None and websocket.client_state != WebSocketState.DISCONNECTED:
                    async def send_failure() -> None:
                        async with send_lock:
                            error = binding.failure
                            await websocket.send_json(ErrorMessage(
                                type="error", protocol_version="2.0", session_id=session_id,
                                connection_id=connection_id, seq=0,
                                error=ApiError(code=error.code, message=error.message,
                                               retryable=error.retryable, request_id=uuid4()),
                            ).model_dump(mode="json"))

                    try:
                        await asyncio.wait_for(send_failure(), policy.send_timeout_seconds)
                    except (asyncio.TimeoutError, RuntimeError, WebSocketDisconnect):
                        pass
                try:
                    await _stop_live(binding, end_reason)
                except (SQLAlchemyError, IdentityError):
                    # 存储不可用时仍关闭业务流；失败收尾由任务登记记录，不能伪报已保存。
                    pass
            finally:
                if websocket.client_state != WebSocketState.DISCONNECTED:
                    try:
                        close_code = 1000
                        if binding.failure is not None:
                            close_code = (1001 if binding.failure.code == "SESSION_CLOSED" else
                                          1011 if binding.failure.retryable else 1008)
                        if binding.close_code is not None:
                            close_code = binding.close_code
                        await asyncio.wait_for(websocket.close(code=close_code), policy.send_timeout_seconds)
                    except (asyncio.TimeoutError, RuntimeError, WebSocketDisconnect):
                        pass

    return router
