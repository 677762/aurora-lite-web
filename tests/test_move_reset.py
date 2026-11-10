"""D3 验收测试：手动移动、场景重置及对应 HTTP 接口。

覆盖合同第 1—4 节与 D3 任务单：
- 四方向、边界/墙/障碍/火点（含 observed）禁行、running 拒绝、设备格可通行不触发检查。
- 成功只移动一格、steps+1、中文日志；idle/paused 保持、complete 转 paused、失败全状态不变。
- reset 任意模式恢复初始场景、scene_id 逐次 +1、保留锁实例、返回深复制。
- HTTP 成功封装、400/404/405/413、非法/截断正文、65536/65537、连接复用与 reset 联动。
"""

import json
from control_test_client import guard_headers, business_state
import socket
import threading
import unittest
import urllib.error
import urllib.request

from server import DEVICES, START, WALLS, World, create_server
from unittest.mock import patch as random_patch


def setUpModule():
    """Keep legacy scenarios deterministic; automatic fire is tested separately."""
    no_spontaneous_fire = random_patch("server.random.random", return_value=1.0)
    no_spontaneous_fire.start()
    unittest.addModuleCleanup(no_spontaneous_fire.stop)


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


class WorldMoveTests(unittest.TestCase):
    def setUp(self):
        self.world = World()

    def test_each_direction_moves_exactly_one_cell(self):
        expected = {"up": [1, 0], "down": [1, 2], "left": [0, 1], "right": [2, 1]}
        for direction, robot in expected.items():
            world = World()
            ok, message, snapshot = world.move(direction)
            self.assertTrue(ok, (direction, message))
            self.assertEqual(snapshot["robot"], robot)
            self.assertEqual(snapshot["steps"], 1)
            self.assertEqual(snapshot["mode"], "idle")
            self.assertEqual(snapshot["logs"], [f"手动移动到 ({robot[0]}, {robot[1]})。"])

    def test_move_updates_only_robot_steps_and_logs(self):
        before = self.world.snapshot()
        ok, _, after = self.world.move("right")
        self.assertTrue(ok)
        self.assertEqual(after["robot"], [2, 1])
        self.assertEqual(after["steps"], before["steps"] + 1)
        self.assertEqual(after["logs"], ["手动移动到 (2, 1)。"])
        for field in ("scene_id", "width", "height", "walls", "obstacles", "fires",
                      "mode", "devices", "target", "target_kind", "path", "events"):
            self.assertEqual(after[field], before[field], field)

    def test_move_recomputes_existing_device_plan(self):
        self.world.target = "D1"
        self.world.target_kind = "device"
        self.world.path = [[1, 1], [1, 2]]
        ok, _, snapshot = self.world.move("right")
        self.assertTrue(ok)
        self.assertTrue(snapshot["path"])
        self.assertEqual(snapshot["path"][0], [2, 1])
        self.assertEqual(snapshot["path"][-1], [3, 2])
        for first, second in zip(snapshot["path"], snapshot["path"][1:]):
            self.assertEqual(abs(first[0] - second[0]) + abs(first[1] - second[1]), 1)

    def test_move_clears_stale_path_without_target(self):
        self.world.path = [[1, 1], [2, 1]]
        _, _, snapshot = self.world.move("right")
        self.assertEqual(snapshot["path"], [])

    def test_paused_keeps_paused(self):
        self.world.mode = "paused"
        ok, _, snapshot = self.world.move("right")
        self.assertTrue(ok)
        self.assertEqual(snapshot["mode"], "paused")

    def test_complete_moves_into_paused(self):
        self.world.mode = "complete"
        ok, _, snapshot = self.world.move("right")
        self.assertTrue(ok)
        self.assertEqual(snapshot["mode"], "paused")

    def test_running_rejects_manual_move(self):
        self.world.mode = "running"
        before = self.world.snapshot()
        ok, message, snapshot = self.world.move("right")
        self.assertFalse(ok)
        self.assertIsNone(snapshot)
        self.assertTrue(message)
        self.assertEqual(self.world.snapshot(), before)

    def test_wall_blocks(self):
        self.world.robot = [5, 2]
        ok, message, snapshot = self.world.move("right")
        self.assertFalse(ok)
        self.assertIsNone(snapshot)
        self.assertTrue(message)
        self.assertEqual(self.world.snapshot()["robot"], [5, 2])
        self.assertEqual(self.world.snapshot()["steps"], 0)

    def test_dynamic_obstacle_blocks(self):
        self.world.obstacles = [[2, 1]]
        before = self.world.snapshot()
        ok, _, _ = self.world.move("right")
        self.assertFalse(ok)
        self.assertEqual(self.world.snapshot(), before)

    def test_fire_blocks_even_when_observed(self):
        for observed in (False, True):
            world = World()
            world.fires = [{"id": "F1", "x": 2, "y": 1, "observed": observed}]
            before = world.snapshot()
            ok, _, _ = world.move("right")
            self.assertFalse(ok, observed)
            self.assertEqual(world.snapshot(), before)

    def test_out_of_bounds_blocks(self):
        cases = (([0, 5], "left"), ([17, 5], "right"), ([5, 0], "up"), ([5, 11], "down"))
        for robot, direction in cases:
            world = World()
            world.robot = list(robot)
            before = world.snapshot()
            ok, _, _ = world.move(direction)
            self.assertFalse(ok, (robot, direction))
            self.assertEqual(world.snapshot(), before)

    def test_invalid_directions_are_rejected(self):
        for direction in ("UP", "Up", " up", "north", "", None, 1, True, ["up"], {}):
            before = self.world.snapshot()
            ok, message, snapshot = self.world.move(direction)
            self.assertFalse(ok, direction)
            self.assertIsNone(snapshot)
            self.assertTrue(message)
            self.assertEqual(self.world.snapshot(), before)

    def test_device_cell_is_passable_without_triggers(self):
        self.world.robot = [2, 2]
        ok, _, snapshot = self.world.move("right")
        self.assertTrue(ok)
        self.assertEqual(snapshot["robot"], [3, 2])
        d1 = snapshot["devices"][0]
        self.assertFalse(d1["checked"])
        self.assertFalse(d1["fault"])
        self.assertEqual(snapshot["events"], [])

    def test_failed_move_does_not_change_any_state(self):
        self.world.obstacles = [[2, 1]]
        self.world.logs = ["既有日志"]
        before = self.world.snapshot()
        self.world.move("right")
        self.world.move("sideways")
        self.assertEqual(self.world.snapshot(), before)

    def test_returned_state_is_independent_copy(self):
        ok, _, snapshot = self.world.move("right")
        self.assertTrue(ok)
        snapshot["robot"][0] = 99
        snapshot["devices"][0]["checked"] = True
        snapshot["logs"].append("外部修改")
        self.assertEqual(self.world.snapshot()["robot"], [2, 1])
        self.assertFalse(self.world.snapshot()["devices"][0]["checked"])
        self.assertEqual(self.world.snapshot()["logs"], ["手动移动到 (2, 1)。"])

    def test_concurrent_successful_moves_are_consistent(self):
        results = []

        def worker():
            results.append(self.world.move("right")[0])

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=20)
        self.assertEqual(results.count(True), 8)
        final = self.world.snapshot()
        self.assertEqual(final["robot"], [9, 1])
        self.assertEqual(final["steps"], 8)


class WorldResetTests(unittest.TestCase):
    def setUp(self):
        self.world = World()

    def test_reset_restores_contract_initial_state(self):
        self.world.move("right")
        self.world.mode = "running"
        self.world.obstacles = [[2, 1]]
        self.world.fires = [{"id": "F1", "x": 4, "y": 4, "observed": True}]
        self.world.devices[0]["checked"] = True
        self.world.devices[0]["fault"] = True
        self.world.target = "D1"
        self.world.target_kind = "device"
        self.world.path = [[1, 1], [2, 1]]
        self.world.logs = ["旧日志"]
        self.world.events = [{"id": 1}]
        ok, message, snapshot = self.world.reset()
        self.assertTrue(ok)
        self.assertTrue(message)
        expected = dict(EXPECTED_STATE, scene_id=2)
        self.assertEqual(snapshot, expected)
        self.assertEqual(self.world.snapshot(), expected)

    def test_reset_increments_scene_id_each_time(self):
        self.world.reset()
        self.assertEqual(self.world.snapshot()["scene_id"], 2)
        self.world.reset()
        self.assertEqual(self.world.snapshot()["scene_id"], 3)

    def test_reset_works_in_every_mode(self):
        for mode in ("idle", "running", "paused", "complete"):
            world = World()
            world.mode = mode
            ok, _, snapshot = world.reset()
            self.assertTrue(ok, mode)
            self.assertEqual(snapshot["mode"], "idle")
            self.assertEqual(snapshot["robot"], [1, 1])

    def test_reset_clears_logs_and_events(self):
        self.world.move("right")
        self.world.events = [{"id": 1}]
        _, _, snapshot = self.world.reset()
        self.assertEqual(snapshot["logs"], [])
        self.assertEqual(snapshot["events"], [])

    def test_reset_restores_walls_and_clears_obstacles(self):
        self.world.walls = []
        self.world.obstacles = [[2, 1]]
        _, _, snapshot = self.world.reset()
        self.assertEqual(snapshot["walls"], [list(cell) for cell in WALLS])
        self.assertEqual(snapshot["obstacles"], [])

    def test_reset_keeps_same_lock_instance(self):
        lock = self.world._lock
        self.world.reset()
        self.assertIs(self.world._lock, lock)

    def test_reset_returned_state_is_independent_copy(self):
        _, _, snapshot = self.world.reset()
        snapshot["devices"][0]["checked"] = True
        snapshot["logs"].append("外部修改")
        self.assertFalse(self.world.snapshot()["devices"][0]["checked"])
        self.assertEqual(self.world.snapshot()["logs"], [])


class MoveResetHttpTests(unittest.TestCase):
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

    def post_json(self, path, payload):
        return self.request(path, "POST", json.dumps(payload).encode("utf-8"),
                            "application/json")

    def raw_request(self, payload):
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

    def test_move_success_wrapper_and_headers(self):
        status, headers, body = self.post_json("/api/move", {"direction": "right"})
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Content-Type"), "application/json; charset=utf-8")
        self.assertEqual(headers.get("Cache-Control"), "no-store")
        self.assertEqual(int(headers.get("Content-Length")), len(body))
        payload = json.loads(body)
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["message"])
        self.assertEqual(payload["state"]["robot"], [2, 1])
        self.assertEqual(payload["state"]["steps"], 1)

    def test_get_reflects_move(self):
        self.post_json("/api/move", {"direction": "right"})
        status, _, body = self.request("/api/state")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["robot"], [2, 1])

    def test_move_invalid_direction_returns_400(self):
        before = self.world.snapshot()
        status, headers, body = self.post_json("/api/move", {"direction": "UP"})
        self.assertEqual(status, 400)
        self.assertIn("application/json", headers.get("Content-Type"))
        payload = json.loads(body)
        self.assertFalse(payload["ok"])
        self.assertNotIn("state", payload)
        self.assertEqual(self.world.snapshot(), before)

    def test_move_missing_or_extra_fields_return_400(self):
        for payload in ({}, {"x": 1}, {"direction": "up", "x": 1}):
            status, _, body = self.post_json("/api/move", payload)
            self.assertEqual(status, 400, payload)
            self.assertEqual(json.loads(body)["ok"], False)
        self.assertEqual(self.world.snapshot(), EXPECTED_STATE)

    def test_move_invalid_json_inputs_return_400(self):
        cases = (b"", b"{not json", b"[]", b'"up"', b"\xff\xfe")
        for body in cases:
            status, _, response = self.request("/api/move", "POST", body,
                                               "application/json")
            self.assertEqual(status, 400, body)
            self.assertEqual(json.loads(response)["ok"], False)
        self.assertEqual(self.world.snapshot(), EXPECTED_STATE)

    def test_move_running_returns_400(self):
        self.world.mode = "running"
        status, _, body = self.post_json("/api/move", {"direction": "right"})
        self.assertEqual(status, 400)
        self.assertEqual(json.loads(body)["ok"], False)
        self.assertEqual(self.world.snapshot()["robot"], [1, 1])

    def test_move_into_obstacle_returns_400(self):
        self.world.obstacles = [[2, 1]]
        before = self.world.snapshot()
        status, _, body = self.post_json("/api/move", {"direction": "right"})
        self.assertEqual(status, 400)
        self.assertEqual(json.loads(body)["ok"], False)
        self.assertEqual(self.world.snapshot(), before)

    def test_move_body_over_limit_returns_413(self):
        status, _, body = self.request("/api/move", "POST", b"x" * 65537,
                                       "application/json")
        self.assertEqual(status, 413)
        self.assertEqual(json.loads(body)["ok"], False)
        self.assertEqual(self.world.snapshot(), EXPECTED_STATE)

    def test_move_accepts_65536_byte_body(self):
        body = b'{"direction":"right"}' + b" " * (65536 - len('{"direction":"right"}'))
        status, _, response = self.request("/api/move", "POST", body,
                                           "application/json")
        self.assertEqual(status, 200, response)
        self.assertEqual(json.loads(response)["state"]["robot"], [2, 1])

    def test_truncated_move_body_returns_400_without_moving(self):
        raw = self.raw_request(
            b"POST /api/move HTTP/1.1\r\n"
            b"Host: 127.0.0.1\r\n"
            b"Content-Type: application/json\r\n"
            b"Content-Length: 10\r\n"
            b"Connection: close\r\n\r\n"
            b"xx"
        )
        head, _, body = raw.partition(b"\r\n\r\n")
        self.assertTrue(head.startswith(b"HTTP/1.1 400"), head)
        self.assertEqual(json.loads(body)["ok"], False)
        self.assertEqual(self.world.snapshot(), EXPECTED_STATE)

    def test_reset_success_restores_scene(self):
        self.post_json("/api/move", {"direction": "right"})
        status, _, body = self.post_json("/api/reset", {})
        self.assertEqual(status, 200)
        payload = json.loads(body)
        self.assertTrue(payload["ok"])
        expected = dict(EXPECTED_STATE, scene_id=2)
        self.assertEqual(business_state(payload["state"]), expected)
        self.assertEqual(self.world.snapshot(), expected)

    def test_reset_increments_scene_id_across_calls(self):
        first = json.loads(self.post_json("/api/reset", {})[2])["state"]["scene_id"]
        second = json.loads(self.post_json("/api/reset", {})[2])["state"]["scene_id"]
        self.assertEqual((first, second), (2, 3))

    def test_reset_rejects_parameters(self):
        status, _, body = self.post_json("/api/reset", {"x": 1})
        self.assertEqual(status, 400)
        self.assertEqual(json.loads(body)["ok"], False)
        self.assertEqual(self.world.snapshot()["scene_id"], 1)

    def test_reset_empty_body_returns_400(self):
        status, _, body = self.request("/api/reset", "POST", b"",
                                       "application/json")
        self.assertEqual(status, 400)
        self.assertEqual(json.loads(body)["ok"], False)

    def test_reset_works_from_running(self):
        self.world.mode = "running"
        status, _, body = self.post_json("/api/reset", {})
        self.assertEqual(status, 200)
        payload = json.loads(body)
        self.assertEqual(payload["state"]["mode"], "idle")
        self.assertEqual(payload["state"]["robot"], [1, 1])

    def test_wrong_methods_on_new_paths_return_405(self):
        for path in ("/api/move", "/api/reset"):
            status, headers, body = self.request(path, "GET")
            self.assertEqual(status, 405, path)
            self.assertIn("application/json", headers.get("Content-Type"))
            self.assertEqual(json.loads(body)["ok"], False)

    def test_head_move_returns_405_without_body(self):
        status, headers, body = self.request("/api/move", "HEAD")
        self.assertEqual(status, 405)
        self.assertEqual(body, b"")
        self.assertIn("application/json", headers.get("Content-Type"))

    def test_unknown_post_path_still_404(self):
        status, _, body = self.post_json("/api/unknown", {})
        self.assertEqual(status, 404)
        self.assertEqual(json.loads(body)["ok"], False)

    def test_connection_reuse_after_move(self):
        import http.client

        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.request("POST", "/api/move", body=b'{"direction":"right"}',
                         headers={**guard_headers(self.httpd), "Content-Type": "application/json"})
            first = conn.getresponse()
            self.assertEqual(first.status, 200)
            self.assertTrue(json.loads(first.read())["ok"])

            conn.request("GET", "/api/state")
            second = conn.getresponse()
            self.assertEqual(second.status, 200)
            self.assertEqual(json.loads(second.read())["robot"], [2, 1])
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
