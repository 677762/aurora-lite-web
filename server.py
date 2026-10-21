"""AURORA Lite D1：Python 权威状态与只读 HTTP 基础服务。

职责边界（D1）：
- `World` 保存合同第 3 节的完整初始状态，是所有后续阶段的唯一权威状态源。
- `GET /api/state` 只读返回原始状态快照；不实现移动、BFS、巡检、火情、reset 等后续阶段能力。
- 所有方法（含 GET/HEAD）共用同一请求体校验：超过 65536 字节返回 413；合法长度的请求体
  在读走后再响应，保证同一连接上的后续请求不被残留字节污染。
- 未知路径 404、已实现路径的不支持方法 405、非法请求体 400、意外错误 500；
  错误形状统一为 `{"ok": false, "message": "中文说明"}`，任何错误都不改变 World。
- 500 只向浏览器返回通用说明，异常细节仅写入服务端 stderr。

依赖：仅 Python 标准库。
"""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import RLock
from urllib.parse import urlsplit
import json
import select
import sys
import traceback

WIDTH = 18
HEIGHT = 12
START = (1, 1)

# 合同第 1 节：固定墙、设备坐标与名称。顺序即快照中的返回顺序。
WALLS = ((8, 2), (8, 3), (8, 4), (8, 6), (8, 7), (8, 8), (8, 9))
DEVICES = (
    {"id": "D1", "name": "设备1", "x": 3, "y": 2, "fault": False, "checked": False},
    {"id": "D2", "name": "设备2", "x": 14, "y": 2, "fault": False, "checked": False},
    {"id": "D3", "name": "设备3", "x": 3, "y": 9, "fault": False, "checked": False},
    {"id": "D4", "name": "设备4", "x": 14, "y": 9, "fault": False, "checked": False},
)

MAX_BODY_BYTES = 65536  # 合同第 2 节：超过 65536 字节的请求体返回 413
DRAIN_LIMIT_BYTES = 1024 * 1024  # 413 前最多丢弃这么多字节，避免连接被 RST 打断
DRAIN_TIMEOUT_SECONDS = 0.2


class World:
    """唯一权威状态；所有读取经同一把锁，快照为深复制。"""

    def __init__(self) -> None:
        self._lock = RLock()
        self.scene_id = 1
        self.width = WIDTH
        self.height = HEIGHT
        self.walls = [list(cell) for cell in WALLS]
        self.obstacles: list[list[int]] = []
        self.fires: list[dict] = []
        self.robot = list(START)
        self.mode = "idle"
        self.steps = 0
        self.devices = [dict(device) for device in DEVICES]
        self.target: str | None = None
        self.target_kind: str | None = None
        self.path: list[list[int]] = []
        self.logs: list[str] = []
        self.events: list[dict] = []

    def snapshot(self) -> dict:
        """返回与内部状态无共享引用的深复制，调用方修改不会影响 World。"""
        with self._lock:
            return {
                "scene_id": self.scene_id,
                "width": self.width,
                "height": self.height,
                "walls": [list(cell) for cell in self.walls],
                "obstacles": [list(cell) for cell in self.obstacles],
                "fires": [dict(fire) for fire in self.fires],
                "robot": list(self.robot),
                "mode": self.mode,
                "steps": self.steps,
                "devices": [dict(device) for device in self.devices],
                "target": self.target,
                "target_kind": self.target_kind,
                "path": [list(cell) for cell in self.path],
                "logs": list(self.logs),
                "events": [dict(event) for event in self.events],
            }


class AuroraServer(ThreadingHTTPServer):
    """持有本服务对应 World 的 ThreadingHTTPServer。"""

    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 64

    def __init__(self, server_address, handler_class, world: World) -> None:
        self.world = world
        super().__init__(server_address, handler_class)


class _AuroraHandler(BaseHTTPRequestHandler):
    server_version = "AuroraLite/0.1"
    protocol_version = "HTTP/1.1"
    timeout = 10
    _response_started = False

    # --- 响应工具 ---------------------------------------------------------

    def log_message(self, format, *args):  # noqa: A002 - 与基类签名保持一致
        """本演示不需要逐请求访问日志；未处理异常由 _record_exception 记录。"""

    def _send_json(self, payload: dict, status: int = 200, *, with_body: bool = True,
                   close: bool = False) -> None:
        # 先序列化再发头：序列化失败时仍可回 500，而不会留下半截响应。
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._response_started = True
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        if close:
            self.send_header("Connection", "close")
            self.close_connection = True
        self.end_headers()
        if with_body:
            self.wfile.write(data)

    def _error(self, status: int, message: str, *, with_body: bool = True,
               close: bool = False) -> None:
        self._send_json({"ok": False, "message": message}, status,
                        with_body=with_body, close=close)

    def _record_exception(self) -> None:
        """只写服务端 stderr；绝不把异常文本放进 HTTP 响应。"""
        try:
            path = urlsplit(self.path).path
        except Exception:  # noqa: BLE001 - 记录本身不能再次抛出
            path = "<unknown>"
        try:
            stream = sys.stderr
            if stream is None:
                return
            stream.write(f"[aurora] 未处理异常：{self.command} {path}\n")
            traceback.print_exc(file=stream)
        except Exception:  # noqa: BLE001 - 日志不可用时宁可静默
            pass

    def _server_error(self, *, head_only: bool = False) -> None:
        self._record_exception()
        self.close_connection = True
        if self._response_started:
            return  # 响应已开始，无法再补一个完整的 500
        try:
            self._error(500, "服务器内部错误，请稍后重试。",
                        with_body=not head_only, close=True)
        except Exception:  # noqa: BLE001 - 连接已坏时无法再回应
            pass

    # --- 请求体处理 -------------------------------------------------------

    def _declared_length(self) -> int | None:
        raw = self.headers.get("Content-Length")
        if raw is None:
            return 0
        try:
            value = int(raw)
        except (TypeError, ValueError):
            return None
        return value if value >= 0 else None

    def _discard_body(self, length: int) -> bool:
        remaining = length
        while remaining > 0:
            chunk = self.rfile.read(min(remaining, MAX_BODY_BYTES))
            if not chunk:
                return False
            remaining -= len(chunk)
        return True

    def _drain_available(self) -> None:
        """关闭连接前读走已到达的字节，降低 RST 丢弃响应的概率。"""
        timeout = DRAIN_TIMEOUT_SECONDS
        try:
            while select.select([self.connection], [], [], timeout)[0]:
                if not self.connection.recv(MAX_BODY_BYTES):
                    break
                # 第一次等待后立即排空，不额外阻塞。
                timeout = 0.0
        except (OSError, ValueError):
            pass

    def _reject_body(self, *, head_only: bool = False) -> bool:
        """在路径分发前完成请求体校验。返回 True 表示已发送错误响应。"""
        with_body = not head_only
        if self.headers.get("Transfer-Encoding"):
            self._drain_available()
            self._error(400, "不支持分块传输，请使用 Content-Length。",
                        with_body=with_body, close=True)
            return True
        length = self._declared_length()
        if length is None:
            self._error(400, "Content-Length 无效。", with_body=with_body, close=True)
            return True
        if length > MAX_BODY_BYTES:
            if length <= DRAIN_LIMIT_BYTES:
                self._discard_body(length)
            else:
                self._drain_available()
            self._error(413, "请求体过大，最多允许 65536 字节。",
                        with_body=with_body, close=True)
            return True
        if not self._discard_body(length):
            self.close_connection = True
        return False

    # --- 方法分发 ---------------------------------------------------------

    def _serve(self, *, head_only: bool) -> None:
        self._response_started = False
        try:
            if self._reject_body(head_only=head_only):
                return
            if urlsplit(self.path).path == "/api/state":
                payload = self.server.world.snapshot()  # type: ignore[attr-defined]
                self._send_json(payload, with_body=not head_only)
                return
            self._error(404, "接口或资源不存在。", with_body=not head_only)
        except Exception:  # noqa: BLE001 - 统一转 500，细节只写服务端日志
            self._server_error(head_only=head_only)

    def do_GET(self) -> None:
        self._serve(head_only=False)

    def do_HEAD(self) -> None:
        self._serve(head_only=True)

    def do_POST(self) -> None:
        self._response_started = False
        try:
            if self._reject_body():
                return
            if urlsplit(self.path).path == "/api/state":
                self._error(405, "该接口只支持 GET。")
                return
            # D1 未实现任何 POST 接口；不得伪造成功。
            self._error(404, "接口不存在或尚未实现。")
        except Exception:  # noqa: BLE001
            self._server_error()

    def _other_method(self) -> None:
        self._response_started = False
        try:
            if self._reject_body():
                return
            if urlsplit(self.path).path == "/api/state":
                self._error(405, "该接口不支持此请求方法。")
                return
            self._error(404, "接口不存在或尚未实现。")
        except Exception:  # noqa: BLE001
            self._server_error()

    # CONNECT 仅返回 JSON 错误，不实现代理/隧道。
    do_PUT = do_DELETE = do_PATCH = do_OPTIONS = do_TRACE = do_CONNECT = _other_method


def create_server(host: str = "127.0.0.1", port: int = 8000,
                  world: World | None = None) -> ThreadingHTTPServer:
    """绑定端口并返回服务器；不启动 serve_forever，不阻塞调用方。"""
    return AuroraServer((host, port), _AuroraHandler, world if world is not None else World())


def main() -> None:
    httpd = create_server()
    host, port = httpd.server_address[:2]
    print(f"AURORA Lite D1 服务已启动：http://{host}:{port}  （按 Ctrl+C 停止）", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n服务已停止。", flush=True)
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
