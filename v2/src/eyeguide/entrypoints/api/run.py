"""受控开发启动入口：固定单 worker，并在传输层限制 WebSocket 消息大小。"""

import argparse

import uvicorn

from eyeguide.runtime.connection_lease import ConnectionPolicy


def main() -> None:
    parser = argparse.ArgumentParser(description="启动已鉴权的 EyeGuide V2 API")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8002)
    arguments = parser.parse_args()
    if not 1 <= arguments.port <= 65535:
        parser.error("端口必须在 1—65535 范围内")
    # 应用层检查发生在 ASGI 收到消息之后，不能替代此处的传输层上限。
    uvicorn.run(
        "eyeguide.entrypoints.api.v2_app:create_app", factory=True,
        host=arguments.host, port=arguments.port, workers=1,
        ws="websockets-sansio", ws_max_size=ConnectionPolicy().max_message_bytes,
    )


if __name__ == "__main__":
    main()
