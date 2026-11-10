"""D1 验收测试：基础状态、快照隔离、HTTP 语义与错误处理。

覆盖合同第 2、3 节与 D1 任务单：
- 初始状态精确等于合同示例（18×12、18 格固定墙、D1～D4、基础字段）。
- snapshot() 返回深复制，实例之间不共享可变数据。
- 真实 HTTP 临时端口：原始状态、UTF-8 中文、Content-Length、no-store。
- 重复与并发 GET 不改变状态。
- 404 / 405 / 413 的错误形状，且错误后状态不变。
- HEAD 不发送响应体；import server 不监听端口。
"""

import contextlib
import http.client
import io
import json
from control_test_client import guard_headers, business_state
import socket
import subprocess
import sys
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

import server
from server import HEIGHT, WIDTH, World, create_server
from unittest.mock import patch as random_patch


def setUpModule():
    """Keep legacy scenarios deterministic; automatic fire is tested separately."""
    no_spontaneous_fire = random_patch("server.random.random", return_value=1.0)
    no_spontaneous_fire.start()
    unittest.addModuleCleanup(no_spontaneous_fire.stop)


ROOT = Path(__file__).resolve().parent.parent

EXPECTED_STATE = {
    "patrol": {"config": {"mode": "cycle", "rounds": 5, "fire_rule": "per_round", "fire_probability": 25, "rest_seconds": 6},
               "round_id": 0, "phase": "ready", "depart_at": None, "auto_requested": False, "history": [], "deferred_fire_ids": []},
    "navigation": {"waiting": False, "trapped": False, "blocked": []},
    "scene_id": 1,
    "width": 18,
    "height": 12,
    "walls": [[6, 2], [6, 3], [6, 4], [6, 5], [11, 1], [11, 2], [11, 3], [8, 7], [9, 7], [10, 7], [11, 7], [4, 8], [4, 9], [4, 10], [15, 5], [15, 6], [15, 7], [15, 8]],
    "obstacles": [],
    "fires": [],
    "incidents": [],
    "robot": [1, 1],
    "mode": "idle",
    "steps": 0,
    "devices": [
        {"id": "D1", "name": "设备1", "x": 3, "y": 2, "fault": False, "checked": False},
        {"id": "D2", "name": "设备2", "x": 3, "y": 9, "fault": False, "checked": False},
        {"id": "D3", "name": "设备3", "x": 14, "y": 9, "fault": False, "checked": False},
        {"id": "D4", "name": "设备4", "x": 14, "y": 2, "fault": False, "checked": False},
    ],
    "target": None,
    "target_kind": None,
    "path": [],
    "logs": [],
    "events": [],
    "trail": [[1, 1]],
    "trail_truncated": False,
    "metrics": {
        "steps": 0,
        "devices_checked": 0,
        "devices_total": 4,
        "completion_pct": 0,
        "fires_active": 0,
        "fire_photos_requested": 0,
        "replans": 0,
    },
}


class WorldStateTests(unittest.TestCase):
    """World 初始状态与快照隔离。"""

    def test_initial_state_matches_contract(self):
        self.assertEqual(World().snapshot(), EXPECTED_STATE)

    def test_map_constants(self):
        self.assertEqual((WIDTH, HEIGHT), (18, 12))
        self.assertEqual(server.START, (1, 1))

    def test_snapshot_is_deep_copy(self):
        world = World()
        snapshot = world.snapshot()
        snapshot["walls"].append([0, 0])
        snapshot["devices"][0]["checked"] = True
        snapshot["robot"][0] = 99
        snapshot["logs"].append("被外部修改")
        self.assertEqual(world.snapshot(), EXPECTED_STATE)

    def test_instances_are_independent(self):
        first, second = World(), World()
        first.devices[0]["checked"] = True
        self.assertTrue(first.snapshot()["devices"][0]["checked"])
        self.assertFalse(second.snapshot()["devices"][0]["checked"])
        self.assertEqual(second.snapshot(), EXPECTED_STATE)


class HttpApiTests(unittest.TestCase):
    """真实 HTTP 行为；服务器绑定 127.0.0.1:0，测试结束关闭并回收线程。"""

    def setUp(self):
        self.world = World()
        self.httpd = create_server("127.0.0.1", 0, self.world)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop_server)

    def _stop_server(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=10)

    def url(self, path):
        return "http://127.0.0.1:%d%s" % (self.port, path)

    def request(self, path, method="GET", body=None, content_type=None):
        request = urllib.request.Request(self.url(path), data=body, method=method)
        if method == "POST":
            for name, value in guard_headers(self.httpd).items():
                request.add_header(name, value)
        if content_type:
            request.add_header("Content-Type", content_type)
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status, response.headers, response.read()
        except urllib.error.HTTPError as error:
            return error.code, error.headers, error.read()

    def post(self, path, payload):
        body = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
        return self.request(path, "POST", body, "application/json")

    def raw_request(self, payload):
        """原样发送字节并读回完整响应，用于构造不符合 http.client 规范的请求。"""
        with socket.create_connection(("127.0.0.1", self.port), timeout=10) as sock:
            sock.sendall(payload)
            sock.shutdown(socket.SHUT_WR)
            chunks = []
            while True:
                data = sock.recv(65536)
                if not data:
                    break
                chunks.append(data)
        return b"".join(chunks)

    def custom_request(self, method, path, body=None, headers=None, chunked=False):
        """用 http.client 发送任意方法，返回状态、响应头与正文字节。"""
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.request(method, path, body=body, headers=headers or {},
                         encode_chunked=chunked)
            response = conn.getresponse()
            return response.status, response.headers, response.read()
        finally:
            conn.close()

    def test_get_state_returns_raw_state_with_headers(self):
        status, headers, body = self.request("/api/state")
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Content-Type"), "application/json; charset=utf-8")
        self.assertEqual(headers.get("Cache-Control"), "no-store")
        self.assertEqual(int(headers.get("Content-Length")), len(body))
        self.assertIn("设备1".encode("utf-8"), body)
        self.assertEqual(business_state(json.loads(body)), EXPECTED_STATE)

    def test_get_state_accepts_query_string(self):
        status, _, body = self.request("/api/state?ts=1")
        self.assertEqual(status, 200)
        self.assertEqual(business_state(json.loads(body)), EXPECTED_STATE)

    def test_repeated_gets_do_not_change_state(self):
        for _ in range(5):
            status, _, body = self.request("/api/state")
            self.assertEqual(status, 200)
            self.assertEqual(business_state(json.loads(body)), EXPECTED_STATE)
        self.assertEqual(self.world.snapshot(), EXPECTED_STATE)

    def test_concurrent_reads_are_stable(self):
        results = []
        failures = []

        def worker():
            try:
                for _ in range(4):
                    status, _, body = self.request("/api/state")
                    results.append((status, body))
            except Exception as error:  # noqa: BLE001 - 线程内异常需带回主线程
                failures.append(error)

        threads = [threading.Thread(target=worker) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
        self.assertFalse(failures, failures)
        self.assertEqual(len(results), 16)
        for status, body in results:
            self.assertEqual(status, 200)
            self.assertEqual(business_state(json.loads(body)), EXPECTED_STATE)
        self.assertEqual(self.world.snapshot(), EXPECTED_STATE)

    def test_unknown_paths_return_json_404(self):
        for path in ("/missing.html", "/api", "/api/unknown", "/favicon.ico"):
            status, headers, body = self.request(path)
            self.assertEqual(status, 404, path)
            self.assertIn("application/json", headers.get("Content-Type"))
            payload = json.loads(body)
            self.assertEqual(payload["ok"], False)
            self.assertTrue(payload["message"])
            self.assertEqual(set(payload), {"ok", "message"})

    def test_static_like_paths_are_not_exposed(self):
        status, _, body = self.request("/static/app.js")
        self.assertEqual(status, 404)
        self.assertEqual(json.loads(body)["ok"], False)

    def test_post_to_state_returns_405(self):
        status, headers, body = self.post("/api/state", {})
        self.assertEqual(status, 405)
        self.assertIn("application/json", headers.get("Content-Type"))
        self.assertEqual(json.loads(body)["ok"], False)

    def test_put_to_state_returns_405(self):
        status, _, body = self.request("/api/state", "PUT")
        self.assertEqual(status, 405)
        self.assertEqual(json.loads(body)["ok"], False)

    def test_unknown_post_endpoint_returns_404(self):
        # D10 已实现 photo/complete 与 fire/ack；真正未知路径必须 404。
        status, _, body = self.post("/api/unknown", {})
        self.assertEqual(status, 404)
        payload = json.loads(body)
        self.assertEqual(payload["ok"], False)
        self.assertTrue(payload["message"])

    def test_oversized_body_returns_413(self):
        status, headers, body = self.post("/api/start", b"x" * 65537)
        self.assertEqual(status, 413)
        self.assertIn("application/json", headers.get("Content-Type"))
        payload = json.loads(body)
        self.assertEqual(payload["ok"], False)
        self.assertTrue(payload["message"])
        self.assertEqual(self.world.snapshot(), EXPECTED_STATE)

    def test_body_at_limit_is_not_413(self):
        status, _, body = self.post("/api/start", b"x" * 65536)
        self.assertNotEqual(status, 413)
        self.assertEqual(json.loads(body)["ok"], False)

    def test_errors_do_not_change_state(self):
        self.request("/api/state")
        self.request("/nope")
        self.post("/api/state", {})
        # 非法方向仍走 /api/move 的错误分支，用于验证失败不改变状态。
        self.post("/api/move", {"direction": "sideways"})
        self.post("/api/start", b"x" * 65537)
        self.request("/api/state", "GET", b"x" * 65537, "application/json")
        self.request("/api/state", "HEAD", b"x" * 65537, "application/json")
        self.assertEqual(self.world.snapshot(), EXPECTED_STATE)

    def test_head_returns_no_body(self):
        status, headers, body = self.request("/api/state", "HEAD")
        self.assertEqual(status, 200)
        self.assertEqual(body, b"")
        self.assertEqual(headers.get("Cache-Control"), "no-store")
        self.assertGreater(int(headers.get("Content-Length")), 0)
        self.assertEqual(self.world.snapshot(), EXPECTED_STATE)

    def test_head_unknown_path_returns_404_without_body(self):
        status, headers, body = self.request("/nope", "HEAD")
        self.assertEqual(status, 404)
        self.assertEqual(body, b"")
        self.assertIn("application/json", headers.get("Content-Type"))

    def test_get_with_oversized_body_returns_413(self):
        status, headers, body = self.request(
            "/api/state", "GET", b"x" * 65537, "application/json"
        )
        self.assertEqual(status, 413)
        self.assertIn("application/json", headers.get("Content-Type"))
        self.assertEqual(json.loads(body)["ok"], False)
        self.assertEqual(self.world.snapshot(), EXPECTED_STATE)

    def test_head_with_oversized_body_returns_413_without_body(self):
        status, headers, body = self.request(
            "/api/state", "HEAD", b"x" * 65537, "application/json"
        )
        self.assertEqual(status, 413)
        self.assertEqual(body, b"")
        self.assertIn("application/json", headers.get("Content-Type"))
        self.assertGreater(int(headers.get("Content-Length")), 0)
        self.assertEqual(self.world.snapshot(), EXPECTED_STATE)

    def test_get_consumes_valid_body_and_reuses_connection(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.request("GET", "/api/state", body=b"{}",
                         headers={**guard_headers(self.httpd), "Content-Type": "application/json"})
            first = conn.getresponse()
            self.assertEqual(first.status, 200)
            self.assertEqual(business_state(json.loads(first.read())), EXPECTED_STATE)

            # 同一连接再次请求：若上一次 body 未被消费，这里会读到错位响应。
            conn.request("GET", "/api/state")
            second = conn.getresponse()
            self.assertEqual(second.status, 200)
            self.assertEqual(business_state(json.loads(second.read())), EXPECTED_STATE)
        finally:
            conn.close()
        self.assertEqual(self.world.snapshot(), EXPECTED_STATE)

    def test_head_with_valid_body_keeps_connection_usable(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.request("HEAD", "/api/state", body=b"{}",
                         headers={**guard_headers(self.httpd), "Content-Type": "application/json"})
            first = conn.getresponse()
            self.assertEqual(first.status, 200)
            self.assertEqual(first.read(), b"")

            conn.request("GET", "/api/state")
            second = conn.getresponse()
            self.assertEqual(second.status, 200)
            self.assertEqual(business_state(json.loads(second.read())), EXPECTED_STATE)
        finally:
            conn.close()

    def test_chunked_body_returns_400(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.request("GET", "/api/state", body=iter([b"{}"]),
                         headers={"Transfer-Encoding": "chunked"}, encode_chunked=True)
            response = conn.getresponse()
            body = response.read()
            self.assertEqual(response.status, 400)
            self.assertEqual(json.loads(body)["ok"], False)
        finally:
            conn.close()
        self.assertEqual(self.world.snapshot(), EXPECTED_STATE)

    def test_invalid_content_length_returns_400(self):
        raw = self.raw_request(
            b"GET /api/state HTTP/1.1\r\n"
            b"Host: 127.0.0.1\r\n"
            b"Content-Length: abc\r\n"
            b"Connection: close\r\n\r\n"
        )
        head, _, body = raw.partition(b"\r\n\r\n")
        self.assertTrue(head.startswith(b"HTTP/1.1 400"), head)
        self.assertEqual(json.loads(body)["ok"], False)
        self.assertEqual(self.world.snapshot(), EXPECTED_STATE)

    def test_head_invalid_content_length_returns_400_without_body(self):
        raw = self.raw_request(
            b"HEAD /api/state HTTP/1.1\r\n"
            b"Host: 127.0.0.1\r\n"
            b"Content-Length: abc\r\n"
            b"Connection: close\r\n\r\n"
        )
        head, _, body = raw.partition(b"\r\n\r\n")
        self.assertTrue(head.startswith(b"HTTP/1.1 400"), head)
        self.assertEqual(body, b"")

    def test_connect_returns_json_error_and_keeps_state(self):
        for path, expected in (("/api/state", b"HTTP/1.1 405"),
                               ("/api/unknown", b"HTTP/1.1 404")):
            request_text = (
                f"CONNECT {path} HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{self.port}\r\n"
                "Connection: close\r\n\r\n"
            )
            raw = self.raw_request(request_text.encode("ascii"))
            head, _, body = raw.partition(b"\r\n\r\n")
            self.assertTrue(head.startswith(expected), head)
            payload = json.loads(body)
            self.assertEqual(set(payload), {"ok", "message"})
            self.assertFalse(payload["ok"])
            self.assertEqual(self.world.snapshot(), EXPECTED_STATE)

    # --- 截断请求体与未定义方法（HTTP 边界回归） --------------------------

    def test_truncated_body_get_returns_400_without_state_read(self):
        with mock.patch.object(self.world, "snapshot", wraps=self.world.snapshot) as snapshot:
            raw = self.raw_request(
                b"GET /api/state HTTP/1.1\r\n"
                b"Host: 127.0.0.1\r\n"
                b"Content-Length: 10\r\n"
                b"Connection: close\r\n\r\n"
                b"xx"
            )
        head, _, body = raw.partition(b"\r\n\r\n")
        self.assertTrue(head.startswith(b"HTTP/1.1 400"), head)
        self.assertIn(b"connection: close", head.lower())
        self.assertIn(b"application/json", head.lower())
        payload = json.loads(body)
        self.assertEqual(set(payload), {"ok", "message"})
        self.assertFalse(payload["ok"])
        self.assertEqual(snapshot.call_count, 0)
        self.assertEqual(self.world.snapshot(), EXPECTED_STATE)

    def test_truncated_body_head_returns_400_without_body(self):
        get_raw = self.raw_request(
            b"GET /api/state HTTP/1.1\r\n"
            b"Host: 127.0.0.1\r\n"
            b"Content-Length: 10\r\n"
            b"Connection: close\r\n\r\n"
            b"xx"
        )
        _, _, get_body = get_raw.partition(b"\r\n\r\n")

        head_raw = self.raw_request(
            b"HEAD /api/state HTTP/1.1\r\n"
            b"Host: 127.0.0.1\r\n"
            b"Content-Length: 10\r\n"
            b"Connection: close\r\n\r\n"
            b"xx"
        )
        head, _, body = head_raw.partition(b"\r\n\r\n")
        self.assertTrue(head.startswith(b"HTTP/1.1 400"), head)
        self.assertEqual(body, b"")
        length = None
        for line in head.split(b"\r\n")[1:]:
            if line.lower().startswith(b"content-length:"):
                length = int(line.split(b":", 1)[1])
        self.assertEqual(length, len(get_body))

    def test_truncated_body_post_returns_400_not_405(self):
        with mock.patch.object(self.world, "snapshot", wraps=self.world.snapshot) as snapshot:
            raw = self.raw_request(
                b"POST /api/state HTTP/1.1\r\n"
                b"Host: 127.0.0.1\r\n"
                b"Content-Type: application/json\r\n"
                b"Content-Length: 10\r\n"
                b"Connection: close\r\n\r\n"
                b"xx"
            )
        head, _, body = raw.partition(b"\r\n\r\n")
        self.assertTrue(head.startswith(b"HTTP/1.1 400"), head)
        self.assertEqual(json.loads(body)["ok"], False)
        self.assertEqual(snapshot.call_count, 0)
        self.assertEqual(self.world.snapshot(), EXPECTED_STATE)

    def test_undefined_methods_return_json_405_on_state(self):
        for method in ("PROPFIND", "BREW"):
            status, headers, body = self.custom_request(method, "/api/state")
            self.assertEqual(status, 405, method)
            self.assertEqual(headers.get("Content-Type"),
                             "application/json; charset=utf-8")
            self.assertEqual(headers.get("Cache-Control"), "no-store")
            payload = json.loads(body)
            self.assertEqual(set(payload), {"ok", "message"})
            self.assertFalse(payload["ok"])
        self.assertEqual(self.world.snapshot(), EXPECTED_STATE)

    def test_undefined_methods_return_json_404_on_unknown_path(self):
        for method in ("PROPFIND", "BREW"):
            status, headers, body = self.custom_request(method, "/api/unknown")
            self.assertEqual(status, 404, method)
            self.assertIn("application/json", headers.get("Content-Type"))
            self.assertEqual(json.loads(body)["ok"], False)
        self.assertEqual(self.world.snapshot(), EXPECTED_STATE)

    def test_undefined_method_accepts_65536_body_and_reuses_connection(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.request("BREW", "/api/state", body=b"x" * 65536,
                         headers={**guard_headers(self.httpd), "Content-Type": "application/json"})
            first = conn.getresponse()
            self.assertEqual(first.status, 405)
            self.assertEqual(json.loads(first.read())["ok"], False)

            conn.request("GET", "/api/state")
            second = conn.getresponse()
            self.assertEqual(second.status, 200)
            self.assertEqual(business_state(json.loads(second.read())), EXPECTED_STATE)
        finally:
            conn.close()

    def test_undefined_method_rejects_65537_byte_body(self):
        status, headers, body = self.custom_request(
            "BREW", "/api/state", body=b"x" * 65537,
            headers={**guard_headers(self.httpd), "Content-Type": "application/json"})
        self.assertEqual(status, 413)
        self.assertIn("application/json", headers.get("Content-Type"))
        self.assertEqual(json.loads(body)["ok"], False)
        self.assertEqual(self.world.snapshot(), EXPECTED_STATE)

    def test_undefined_method_rejects_invalid_content_length(self):
        raw = self.raw_request(
            b"BREW /api/state HTTP/1.1\r\n"
            b"Host: 127.0.0.1\r\n"
            b"Content-Length: abc\r\n"
            b"Connection: close\r\n\r\n"
        )
        head, _, body = raw.partition(b"\r\n\r\n")
        self.assertTrue(head.startswith(b"HTTP/1.1 400"), head)
        self.assertEqual(json.loads(body)["ok"], False)

    def test_undefined_method_rejects_chunked_body(self):
        status, headers, body = self.custom_request(
            "BREW", "/api/state", body=iter([b"{}"]),
            headers={"Transfer-Encoding": "chunked"}, chunked=True)
        self.assertEqual(status, 400)
        self.assertEqual(json.loads(body)["ok"], False)
        self.assertEqual(self.world.snapshot(), EXPECTED_STATE)

    def test_snapshot_failure_returns_500_without_leaking_details(self):
        marker = "SECRET_MARKER_500"
        log = io.StringIO()
        with mock.patch.object(self.world, "snapshot", side_effect=RuntimeError(marker)):
            with contextlib.redirect_stderr(log):
                status, headers, body = self.request("/api/state")
        self.assertEqual(status, 500)
        text = body.decode("utf-8")
        payload = json.loads(text)
        self.assertEqual(set(payload), {"ok", "message"})
        self.assertFalse(payload["ok"])
        self.assertIn("application/json", headers.get("Content-Type"))
        self.assertEqual(headers.get("Cache-Control"), "no-store")
        self.assertNotIn(marker, text)
        self.assertNotIn("RuntimeError", text)
        self.assertNotIn("Traceback", text)
        self.assertNotIn(marker, str(dict(headers)))
        self.assertIn(marker, log.getvalue())  # 细节只出现在服务端记录
        self.assertEqual(self.world.snapshot(), EXPECTED_STATE)

    def test_head_failure_returns_500_without_body(self):
        marker = "SECRET_MARKER_HEAD"
        log = io.StringIO()
        with mock.patch.object(self.world, "snapshot", side_effect=RuntimeError(marker)):
            with contextlib.redirect_stderr(log):
                status, headers, body = self.request("/api/state", "HEAD")
        self.assertEqual(status, 500)
        self.assertEqual(body, b"")
        self.assertNotIn(marker, str(dict(headers)))
        self.assertIn(marker, log.getvalue())
        self.assertEqual(self.world.snapshot(), EXPECTED_STATE)


class ServerLifecycleTests(unittest.TestCase):
    """创建与导入行为。"""

    def test_create_server_binds_without_serving(self):
        world = World()
        httpd = create_server("127.0.0.1", 0, world)
        try:
            self.assertIs(httpd.world, world)
            self.assertGreater(httpd.server_address[1], 0)
            self.assertIsInstance(httpd, server.ThreadingHTTPServer)
        finally:
            httpd.server_close()

    def test_import_does_not_start_listening(self):
        result = subprocess.run(
            [sys.executable, "-c", "import server; print('imported')"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("imported", result.stdout)

    def test_main_closes_server_on_keyboard_interrupt(self):
        fake = mock.MagicMock()
        fake.server_address = ("127.0.0.1", 8000)
        fake.serve_forever.side_effect = KeyboardInterrupt
        with mock.patch.object(server, "create_server", return_value=fake):
            with mock.patch("builtins.print"):
                server.main([])
        fake.serve_forever.assert_called_once_with()
        fake.server_close.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
