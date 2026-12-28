"""ASGI 已接收消息后的应用层字节检查；部署仍须设置传输层消息上限。"""

import json
from uuid import uuid4

from fastapi import WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse

from eyeguide.domain.identity import IdentityError
from eyeguide.contracts.models import ApiError, ErrorResponse


async def deny_connection_busy(websocket: WebSocket) -> None:
    """握手前用 HTTP 429 表达配额拒绝；不能依赖尚未升级连接的关闭帧。"""
    if "websocket.http.response" in websocket.scope.get("extensions", {}):
        body = ErrorResponse(error=ApiError(code="BUSY", message="连接资源配额已满",
                                           retryable=True, request_id=uuid4()))
        await websocket.send_denial_response(JSONResponse(
            body.model_dump(mode="json"), status_code=429, headers={"Retry-After": "1"},
        ))
    else:
        await websocket.close(code=1013, reason="BUSY")


async def deny_model_unavailable(websocket: WebSocket, state: str) -> None:
    if "websocket.http.response" in websocket.scope.get("extensions", {}):
        body = ErrorResponse(error=ApiError(code="MODEL_UNAVAILABLE", message="模型尚未就绪或不可用，请检查服务状态",
            retryable=state in ("loading", "warming", "runtime_unavailable"), request_id=uuid4()))
        await websocket.send_denial_response(JSONResponse(body.model_dump(mode="json"), status_code=503))
    else:
        await websocket.close(code=1013, reason="MODEL_UNAVAILABLE")


class IncomingMessageError(IdentityError):
    def __init__(self, code: str, message: str, close_code: int | None = None) -> None:
        super().__init__(code, message)
        self.close_code = close_code


async def read_client_message(websocket: WebSocket, max_bytes: int):
    packet = await websocket.receive()
    if packet["type"] == "websocket.disconnect":
        raise WebSocketDisconnect(packet.get("code", 1000), packet.get("reason", ""))
    text = packet.get("text")
    binary = packet.get("bytes")
    size = len(text) if text is not None else len(binary or b"")
    if size > max_bytes or (text is not None and len(text.encode("utf-8")) > max_bytes):
        raise IncomingMessageError("FRAME_TOO_LARGE", "消息体超出字节上限", 1009)
    if text is None:
        raise IncomingMessageError("BAD_MESSAGE", "当前协议只支持 JSON 文本消息", 1003)

    def invalid_constant(value):
        raise ValueError("non-standard JSON constant")

    try:
        return json.loads(text, parse_constant=invalid_constant)
    except (ValueError, RecursionError) as error:
        raise IncomingMessageError("BAD_MESSAGE", "消息不是有效 JSON") from error
