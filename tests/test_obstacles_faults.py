"""D6 验收测试：动态障碍、设备故障与安全重规划。

覆盖合同第 2—5、11 节与 D6 任务单：
- /api/obstacle 严格参数、切换增删、占用校验、编辑后即时重规划与模式转换。
- /api/fault 严格 ID、切换未 checked 设备故障、运行中允许、不影响目标与路径。
- 故障事件只在自动检查时产生一次；检查前恢复则无事件；检查后禁止切换。
- reset 恢复 18 格固定墙与完整初始场景；并发编辑/step 快照自洽。
- 两个新 HTTP 接口的成功封装、400/404/405/413、HEAD、keep-alive 与静态服务保留。
"""

import json
from control_test_client import guard_headers
import socket
import threading
import unittest
import urllib.error
import urllib.request

from server import WALLS, World, create_server
from unittest.mock import patch as random_patch


def setUpModule():
    """Keep legacy scenarios deterministic; automatic fire is tested separately."""
    no_spontaneous_fire = random_patch("server.random.random", return_value=1.0)
    no_spontaneous_fire.start()
    unittest.addModuleCleanup(no_spontaneous_fire.stop)


WALL_SET = {tuple(cell) for cell in WALLS}
DEVICE_CELLS = {(3, 2), (14, 2), (3, 9), (14, 9)}


class WorldObstacleTests(unittest.TestCase):
    def setUp(self):
        self.world = World()

    def test_toggle_add_and_remove_with_logs(self):
        ok, message, state = self.world.obstacle(2, 2)
        self.assertTrue(ok, message)
        self.assertEqual(state["obstacles"], [[2, 2]])
        self.assertTrue(any("障碍" in line for line in state["logs"]))

        ok, message, state = self.world.obstacle(2, 2)
        self.assertTrue(ok)
        self.assertEqual(state["obstacles"], [])

    def test_toggle_twice_never_duplicates(self):
        for _ in range(3):
            self.world.obstacle(2, 2)
            state = self.world.snapshot()
            self.assertEqual(len(state["obstacles"]),
                             len({tuple(cell) for cell in state["obstacles"]}))
        self.world.obstacle(2, 2)

    def test_invalid_cells_rejected_without_change(self):
        self.world.fires = [{"id": "F1", "x": 5, "y": 4, "observed": True}]
        self.world.devices[0]["checked"] = True
        for x, y in ((True, 2), (2, False), (2.0, 2), ("2", 2), (None, 2),
                     (-1, 2), (18, 2), (2, 12), (6, 2), (1, 1), (3, 2), (5, 4)):
            before = self.world.snapshot()
            ok, message, state = self.world.obstacle(x, y)
            self.assertFalse(ok, (x, y))
            self.assertTrue(message)
            self.assertIsNone(state)
            self.assertEqual(self.world.snapshot(), before, (x, y))

    def test_start_cell_editable_after_robot_leaves(self):
        self.assertTrue(self.world.move("right")[0])
        ok, _, state = self.world.obstacle(1, 1)
        self.assertTrue(ok)
        self.assertEqual(state["obstacles"], [[1, 1]])
        self.assertEqual(state["robot"], [2, 1])
        self.assertEqual(state["mode"], "idle")

    def test_wall_cannot_be_edited(self):
        for x, y in WALLS:
            before = self.world.snapshot()
            ok, _, _ = self.world.obstacle(x, y)
            self.assertFalse(ok, (x, y))
            self.assertEqual(self.world.snapshot(), before)


class WorldObstacleReplanTests(unittest.TestCase):
    def setUp(self):
        self.world = World()

    def test_running_obstacle_on_path_replans_without_moving(self):
        self.world.start()
        before = self.world.snapshot()
        next_cell = before["path"][1]
        ok, message, state = self.world.obstacle(next_cell[0], next_cell[1])
        self.assertTrue(ok, message)
        self.assertEqual(state["mode"], "running")
        self.assertEqual(state["steps"], 0)
        self.assertEqual(state["robot"], [1, 1])
        self.assertEqual(state["target"], "D1")
        self.assertEqual(state["path"][0], state["robot"])
        self.assertNotIn(list(next_cell), state["path"])
        self.assertNotIn(list(next_cell), [list(cell) for cell in state["path"]])

    def test_blocking_all_tasks_waits_then_removal_resumes(self):
        self.world.start()
        for x, y in ((2, 1), (1, 2), (1, 0), (0, 1)):
            self.world.obstacle(x, y)
        state = self.world.snapshot()
        self.assertEqual(state["mode"], "paused")
        self.assertEqual(state["target"], "D1")
        self.assertEqual(state["path"], [])
        self.assertEqual(state["steps"], 0)

        self.world.obstacle(2, 1)
        state = self.world.snapshot()
        self.assertEqual(state["mode"], "running")
        self.assertFalse(state["navigation"]["waiting"])
        self.assertEqual(state["steps"], 0)
        self.assertEqual(state["target"], "D1")
        self.assertTrue(state["path"])
        self.world.start()
        self.assertEqual(self.world.snapshot()["mode"], "running")

    def test_idle_edit_keeps_mode_and_plans(self):
        ok, _, state = self.world.obstacle(2, 2)
        self.assertTrue(ok)
        self.assertEqual(state["mode"], "idle")
        self.assertEqual(state["target"], "D1")
        self.assertTrue(state["path"])
        self.assertEqual(state["steps"], 0)

    def test_complete_edit_stays_complete(self):
        for device in self.world.devices:
            device["checked"] = True
        self.world.start()
        self.assertEqual(self.world.snapshot()["mode"], "complete")
        ok, _, state = self.world.obstacle(2, 2)
        self.assertTrue(ok)
        self.assertEqual(state["mode"], "complete")
        self.assertIsNone(state["target"])
        self.assertEqual(state["path"], [])

    def test_paused_edit_refreshes_plan(self):
        self.world.start()
        self.world.pause()
        ok, _, state = self.world.obstacle(2, 1)
        self.assertTrue(ok)
        self.assertEqual(state["mode"], "paused")
        self.assertEqual(state["target"], "D1")
        self.assertTrue(state["path"])
        self.assertNotIn([2, 1], state["path"])

    def test_obstacle_changes_fire_neighbor_choice(self):
        self.world.robot = [4, 4]
        self.world.devices[0].update(x=5, y=3)  # Custom checkpoint for neighbor tie-break.
        self.assertTrue(self.world.fire(5, 3)[0])
        state = self.world.start()[2]
        self.assertEqual(state["target"], "F1")
        self.assertEqual(state["path"][-1], [4, 3])
        self.assertEqual(state["fires"][0]["observed"], False)

        ok, _, state = self.world.obstacle(4, 3)
        self.assertTrue(ok)
        self.assertEqual(state["mode"], "running")
        self.assertEqual(state["path"][-1], [5, 4])
        self.assertEqual(state["steps"], 0)

        state = self.world.step()[2]
        self.assertEqual(state["steps"], 1)
        self.assertTrue(state["fires"][0]["observed"])
        self.assertEqual(state["robot"], [5, 4])

    def test_obstacle_never_crossed_by_plans(self):
        self.world.start()
        path = self.world.snapshot()["path"]
        for cell in list(path[1:-1]):
            self.world.obstacle(cell[0], cell[1])
        state = self.world.snapshot()
        for cell in state["path"]:
            self.assertNotIn(tuple(cell), {(2, 1), (3, 1)})
        guard = 0
        while self.world.snapshot()["mode"] == "running" and guard < 200:
            before = self.world.snapshot()
            state = self.world.step()[2]
            self.assertNotIn(tuple(state["robot"]),
                             {(tuple(cell)) for cell in state["obstacles"]})
            self.assertNotIn(tuple(state["robot"]), WALL_SET)
            guard += 1


class WorldFaultTests(unittest.TestCase):
    def setUp(self):
        self.world = World()

    def test_toggle_twice_restores_and_keeps_task_state(self):
        self.world.start()
        before = self.world.snapshot()
        ok, message, state = self.world.fault("D1")
        self.assertTrue(ok, message)
        self.assertTrue(state["devices"][0]["fault"])
        self.assertEqual(state["target"], before["target"])
        self.assertEqual(state["target_kind"], before["target_kind"])
        self.assertEqual(state["path"], before["path"])
        self.assertEqual(state["mode"], before["mode"])
        self.assertEqual(state["steps"], before["steps"])
        self.assertEqual(state["robot"], before["robot"])
        self.assertEqual(state["events"], before["events"])
        self.assertFalse(state["devices"][0]["checked"])

        ok, _, state = self.world.fault("D1")
        self.assertTrue(ok)
        self.assertFalse(state["devices"][0]["fault"])

    def test_invalid_ids_rejected_without_change(self):
        for device_id in ("D9", "d1", "D1 ", "", None, 1, True, ["D1"], {"id": "D1"}):
            before = self.world.snapshot()
            ok, message, state = self.world.fault(device_id)
            self.assertFalse(ok, device_id)
            self.assertTrue(message)
            self.assertIsNone(state)
            self.assertEqual(self.world.snapshot(), before, device_id)

    def test_checked_device_rejected(self):
        self.world.devices[0]["checked"] = True
        before = self.world.snapshot()
        ok, _, _ = self.world.fault("D1")
        self.assertFalse(ok)
        self.assertEqual(self.world.snapshot(), before)

    def test_fault_allowed_while_running(self):
        self.world.start()
        before = self.world.snapshot()
        ok, _, state = self.world.fault("D3")
        self.assertTrue(ok)
        self.assertEqual(state["mode"], "running")
        self.assertEqual(state["target"], before["target"])
        self.assertEqual(state["path"], before["path"])
        self.assertTrue(state["devices"][2]["fault"])

    def test_fault_switch_does_not_emit_event(self):
        before_events = self.world.snapshot()["events"]
        self.world.fault("D1")
        self.assertEqual(self.world.snapshot()["events"], before_events)


class WorldFaultEventTests(unittest.TestCase):
    def setUp(self):
        self.world = World()

    def run_to_complete(self):
        guard = 0
        while self.world.snapshot()["mode"] == "running" and guard < 500:
            self.world.step()
            guard += 1

    def test_fault_device_checked_emits_single_event(self):
        self.world.fault("D1")
        self.world.start()
        self.run_to_complete()
        events = self.world.snapshot()["events"]
        self.assertEqual(len(events), 1)
        event = events[0]
        self.assertEqual(event["category"], "device")
        self.assertEqual(event["device_id"], "D1")
        self.assertIsNone(event["fire_id"])
        self.assertTrue(self.world.snapshot()["devices"][0]["checked"])

    def test_fault_cleared_before_check_emits_no_event(self):
        self.world.fault("D1")
        self.world.fault("D1")
        self.world.start()
        self.run_to_complete()
        self.assertEqual(self.world.snapshot()["events"], [])

    def test_fault_toggled_after_check_rejected(self):
        self.world.start()
        guard = 0
        while not self.world.snapshot()["devices"][0]["checked"] and guard < 100:
            self.world.step()
            guard += 1
        self.assertTrue(self.world.snapshot()["devices"][0]["checked"])
        before = self.world.snapshot()
        ok, _, _ = self.world.fault("D1")
        self.assertFalse(ok)
        self.assertEqual(self.world.snapshot(), before)

    def test_only_faulty_devices_emit_events(self):
        self.world.fault("D2")
        self.world.start()
        self.run_to_complete()
        events = self.world.snapshot()["events"]
        self.assertEqual([event["device_id"] for event in events], ["D2"])


class WorldResetTests(unittest.TestCase):
    def test_reset_restores_obstacles_faults_and_walls(self):
        world = World()
        lock = world._lock
        world.obstacle(2, 2)
        world.fault("D1")
        world.move("right")
        world.steps = 5
        world.start()

        ok, _, state = world.reset()
        self.assertTrue(ok)
        self.assertIs(world._lock, lock)
        self.assertEqual(state["scene_id"], 2)
        self.assertEqual(state["walls"], [list(cell) for cell in WALLS])
        self.assertEqual(len(state["walls"]), 18)
        self.assertEqual(state["obstacles"], [])
        self.assertEqual(state["fires"], [])
        self.assertEqual(state["steps"], 0)
        self.assertEqual(state["mode"], "idle")
        self.assertEqual(state["robot"], [1, 1])
        self.assertFalse(any(device["fault"] or device["checked"]
                             for device in state["devices"]))


class ObstacleFaultHttpTests(unittest.TestCase):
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

    def test_obstacle_add_and_remove_wrapper(self):
        status, headers, body = self.post_json("/api/obstacle", {"x": 2, "y": 2})
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Content-Type"), "application/json; charset=utf-8")
        self.assertEqual(headers.get("Cache-Control"), "no-store")
        self.assertEqual(int(headers.get("Content-Length")), len(body))
        payload = json.loads(body)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["state"]["obstacles"], [[2, 2]])

        status, _, body = self.post_json("/api/obstacle", {"x": 2, "y": 2})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["state"]["obstacles"], [])

    def test_obstacle_invalid_payloads(self):
        self.world.fire(3, 2)
        cases = ({}, {"x": 2}, {"y": 2}, {"x": 2, "y": 2, "z": 1},
                 {"x": True, "y": 2}, {"x": 2.0, "y": 2}, {"x": "2", "y": 2},
                 {"x": -1, "y": 2}, {"x": 18, "y": 2}, {"x": 2, "y": 12},
                 {"x": 6, "y": 2}, {"x": 1, "y": 1}, {"x": 3, "y": 2},
                 {"x": 3, "y": 2})
        for payload in cases:
            status, _, body = self.post_json("/api/obstacle", payload)
            self.assertEqual(status, 400, payload)
            self.assertEqual(json.loads(body)["ok"], False)
        self.assertEqual(self.world.snapshot()["obstacles"], [])
        self.assertEqual(len(self.world.snapshot()["fires"]), 1)

    def test_fault_wrapper_and_invalid_payloads(self):
        status, _, body = self.post_json("/api/fault", {"device_id": "D1"})
        self.assertEqual(status, 200)
        payload = json.loads(body)
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["state"]["devices"][0]["fault"])

        status, _, body = self.post_json("/api/fault", {"device_id": "D1"})
        self.assertEqual(status, 200)
        self.assertFalse(json.loads(body)["state"]["devices"][0]["fault"])

        cases = ({}, {"device_id": "D9"}, {"device_id": "d1"}, {"device_id": 1},
                 {"device_id": True}, {"device_id": None},
                 {"device_id": "D1", "x": 1})
        for payload in cases:
            status, _, body = self.post_json("/api/fault", payload)
            self.assertEqual(status, 400, payload)
            self.assertEqual(json.loads(body)["ok"], False)

        self.world.devices[0]["checked"] = True
        before = self.world.snapshot()
        status, _, body = self.post_json("/api/fault", {"device_id": "D1"})
        self.assertEqual(status, 400)
        self.assertEqual(self.world.snapshot(), before)

    def test_wrong_methods_and_head(self):
        for path in ("/api/obstacle", "/api/fault"):
            status, headers, body = self.request(path)
            self.assertEqual(status, 405, path)
            self.assertIn("application/json", headers.get("Content-Type"))
            self.assertEqual(json.loads(body)["ok"], False)

        status, headers, body = self.request("/api/obstacle", "HEAD")
        self.assertEqual(status, 405)
        self.assertEqual(body, b"")
        self.assertIn("application/json", headers.get("Content-Type"))

    def test_body_limits_and_truncation(self):
        status, _, body = self.request("/api/obstacle", "POST", b"x" * 65537,
                                       "application/json")
        self.assertEqual(status, 413)
        self.assertEqual(json.loads(body)["ok"], False)
        self.assertEqual(self.world.snapshot()["obstacles"], [])

        padded = b'{"x":2,"y":2}' + b" " * (65536 - len('{"x":2,"y":2}'))
        status, _, body = self.request("/api/obstacle", "POST", padded,
                                       "application/json")
        self.assertEqual(status, 200, body)
        self.assertEqual(json.loads(body)["state"]["obstacles"], [[2, 2]])

        fresh = World()
        httpd = create_server("127.0.0.1", 0, fresh)
        port = httpd.server_address[1]
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=10) as sock:
                sock.sendall(
                    b"POST /api/fault HTTP/1.1\r\nHost: h\r\n"
                    b"Content-Type: application/json\r\nContent-Length: 10\r\n"
                    b"Connection: close\r\n\r\nxx")
                sock.shutdown(socket.SHUT_WR)
                raw = b""
                while True:
                    data = sock.recv(65536)
                    if not data:
                        break
                    raw += data
            head, _, tail = raw.partition(b"\r\n\r\n")
            self.assertTrue(head.startswith(b"HTTP/1.1 400"), head)
            self.assertEqual(json.loads(tail)["ok"], False)
            self.assertFalse(fresh.snapshot()["devices"][0]["fault"])
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=10)

    def test_running_fault_keeps_plan_over_http(self):
        self.post_json("/api/start", {})
        before = self.world.snapshot()
        status, _, body = self.post_json("/api/fault", {"device_id": "D2"})
        self.assertEqual(status, 200)
        state = json.loads(body)["state"]
        self.assertEqual(state["mode"], "running")
        self.assertEqual(state["target"], before["target"])
        self.assertEqual(state["path"], before["path"])

    def test_keep_alive_after_obstacle_edit(self):
        import http.client

        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.request("POST", "/api/obstacle", body=b'{"x":2,"y":2}',
                         headers={**guard_headers(self.httpd), "Content-Type": "application/json"})
            first = conn.getresponse()
            self.assertEqual(first.status, 200)
            self.assertTrue(json.loads(first.read())["ok"])

            conn.request("GET", "/api/state")
            second = conn.getresponse()
            self.assertEqual(second.status, 200)
            self.assertEqual(json.loads(second.read())["obstacles"], [[2, 2]])
        finally:
            conn.close()

    def test_unknown_future_path_still_404(self):
        # D10 已实现案件接口；真正未知路径必须 404。
        status, _, body = self.post_json("/api/unknown", {})
        self.assertEqual(status, 404)
        self.assertEqual(json.loads(body)["ok"], False)


class ConcurrencyTests(unittest.TestCase):
    def test_mixed_obstacle_edit_and_step(self):
        world = World()
        world.start()
        results = []
        failures = []

        def editor(x, y):
            try:
                results.append(world.obstacle(x, y)[2])
            except Exception as error:  # noqa: BLE001
                failures.append(error)

        def stepper():
            try:
                results.append(world.step()[2])
            except Exception as error:  # noqa: BLE001
                failures.append(error)

        threads = [threading.Thread(target=editor, args=(2, 2)),
                   threading.Thread(target=editor, args=(2, 3)),
                   threading.Thread(target=stepper),
                   threading.Thread(target=stepper),
                   threading.Thread(target=stepper)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=20)
        self.assertFalse(failures, failures)
        for state in results:
            self.assertIn(state["mode"], {"running", "paused", "complete"})
            self.assertEqual(state["target"] is None, state["target_kind"] is None)
            if state["path"]:
                self.assertEqual(state["path"][0], state["robot"])
            obstacles = [tuple(cell) for cell in state["obstacles"]]
            self.assertEqual(len(obstacles), len(set(obstacles)))
            self.assertNotIn(tuple(state["robot"]), obstacles)
            self.assertNotIn(tuple(state["robot"]), WALL_SET)


if __name__ == "__main__":
    unittest.main()
