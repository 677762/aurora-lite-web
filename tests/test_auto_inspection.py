"""D4 验收测试：自动巡检 start/pause/step、设备检查与故障拍照事件。

覆盖合同第 2—4 节与 D4 任务单：
- start 只选目标与计划、不移动；最近设备优先、距离相同按数字序号；无任务 complete、
  全部不可达 paused（保留最小 ID 目标与原因）。
- step 仅 running、每次最多一格、真实位移才 steps+1、到达即检查并只推进一个目标。
- 故障设备首次检查生成一次 device 类 photo_required；正常设备无事件；reset 清空事件与计数。
- 计划失效重算、运行中手动移动拒绝、并发 start/step 一致性、HTTP 校验与既有边界修复。
"""

import http.client
import json
from control_test_client import guard_headers
import socket
import threading
import unittest
import urllib.error
import urllib.request

from server import World, create_server
from unittest.mock import patch as random_patch


def setUpModule():
    """Keep legacy scenarios deterministic; automatic fire is tested separately."""
    no_spontaneous_fire = random_patch("server.random.random", return_value=1.0)
    no_spontaneous_fire.start()
    unittest.addModuleCleanup(no_spontaneous_fire.stop)



def device_order(device):
    return int(device["id"][1:])


def reachable_target(world):
    """测试侧独立按「最短路线、ID 数字序号」推导期望目标。"""
    reachable = []
    for device in world.devices:
        if device["checked"]:
            continue
        route = world.bfs((world.robot[0], world.robot[1]),
                          (device["x"], device["y"]))
        if route:
            reachable.append((len(route), device_order(device), device["id"]))
    reachable.sort()
    return reachable[0][2] if reachable else None


class WorldAutoInspectionTests(unittest.TestCase):
    def setUp(self):
        self.world = World()

    def assert_adjacent_route(self, route, start, goal):
        self.assertTrue(route)
        self.assertEqual(route[0], list(start))
        self.assertEqual(route[-1], list(goal))
        for first, second in zip(route, route[1:]):
            self.assertEqual(abs(first[0] - second[0]) + abs(first[1] - second[1]), 1)

    def test_start_selects_nearest_device_without_acting(self):
        ok, message, state = self.world.start()
        self.assertTrue(ok)
        self.assertTrue(message)
        self.assertEqual(state["mode"], "running")
        self.assertEqual(state["target"], "D1")
        self.assertEqual(state["target_kind"], "device")
        self.assertEqual(state["steps"], 0)
        self.assertEqual(state["robot"], [1, 1])
        self.assertEqual(state["events"], [])
        self.assertFalse(any(device["checked"] for device in state["devices"]))
        self.assert_adjacent_route(state["path"], [1, 1], [3, 2])

    def test_start_is_idempotent_while_running(self):
        self.world.start()
        first = self.world.snapshot()
        self.world.start()
        second = self.world.snapshot()
        self.assertEqual(first, second)
        self.assertEqual(second["mode"], "running")

    def test_start_when_all_devices_checked_completes(self):
        for device in self.world.devices:
            device["checked"] = True
        ok, _, state = self.world.start()
        self.assertTrue(ok)
        self.assertEqual(state["mode"], "complete")
        self.assertIsNone(state["target"])
        self.assertIsNone(state["target_kind"])
        self.assertEqual(state["path"], [])
        self.assertEqual(state["steps"], 0)

    def test_start_pauses_when_every_device_unreachable(self):
        self.world.obstacles = [[1, 0], [2, 1], [1, 2], [0, 1]]
        ok, message, state = self.world.start()
        self.assertTrue(ok)
        self.assertEqual(state["mode"], "paused")
        self.assertEqual(state["target"], "D1")
        self.assertEqual(state["target_kind"], "device")
        self.assertEqual(state["path"], [])
        self.assertEqual(state["steps"], 0)
        self.assertTrue(any("不可达" in line for line in state["logs"]))

    def test_start_waits_for_first_unreachable_device(self):
        # 用动态障碍围住 D1，使它不可达，其余设备仍可达。
        self.world.obstacles = [[2, 2], [3, 1], [4, 2], [3, 3]]
        ok, _, state = self.world.start()
        self.assertTrue(ok)
        self.assertEqual(state["mode"], "paused")
        self.assertEqual(state["target"], "D1")
        self.assertEqual(state["path"], [])

    def test_start_tie_breaks_by_numeric_device_id(self):
        self.world.devices = [
            {"id": "D2", "name": "设备2", "x": 2, "y": 1, "fault": False, "checked": False},
            {"id": "D1", "name": "设备1", "x": 1, "y": 2, "fault": False, "checked": False},
        ]
        ok, _, state = self.world.start()
        self.assertTrue(ok)
        self.assertEqual(state["target"], "D1")
        self.assertEqual(state["path"][-1], [1, 2])

    def test_step_moves_only_one_cell(self):
        self.world.start()
        ok, message, state = self.world.step()
        self.assertTrue(ok, message)
        self.assertEqual(state["steps"], 1)
        self.assertEqual(state["robot"], [2, 1])
        self.assertEqual(state["path"][0], [2, 1])
        self.assertEqual(state["target"], "D1")

    def test_step_rejected_outside_running_and_state_unchanged(self):
        for mode in ("idle", "paused", "complete"):
            world = World()
            world.mode = mode
            before = world.snapshot()
            ok, message, state = world.step()
            self.assertFalse(ok, mode)
            self.assertTrue(message)
            self.assertIsNone(state)
            self.assertEqual(world.snapshot(), before)

    def test_full_patrol_completes_with_shortest_steps(self):
        self.world.start()
        previous = self.world.snapshot()
        checked_order = []
        moves = 0
        guard = 0
        while self.world.snapshot()["mode"] == "running":
            ok, message, state = self.world.step()
            self.assertTrue(ok, message)
            if state["robot"] != previous["robot"]:
                distance = (abs(state["robot"][0] - previous["robot"][0])
                            + abs(state["robot"][1] - previous["robot"][1]))
                self.assertEqual(distance, 1)
                moves += 1
            before_checked = {d["id"] for d in previous["devices"] if d["checked"]}
            after_checked = {d["id"] for d in state["devices"] if d["checked"]}
            checked_order.extend(sorted(after_checked - before_checked))
            previous = state
            guard += 1
            self.assertLess(guard, 500)

        final = self.world.snapshot()
        self.assertEqual(final["mode"], "complete")
        self.assertTrue(all(device["checked"] for device in final["devices"]))
        self.assertEqual(final["target"], None)
        self.assertEqual(final["path"], [])
        self.assertEqual(checked_order, ["D1", "D2", "D3", "D4"])
        self.assertEqual(final["steps"], moves)
        self.assertEqual(final["steps"], 48)

    def test_arrival_checks_device_and_plans_next_without_extra_move(self):
        self.world.start()
        state = None
        for _ in range(3):
            ok, message, state = self.world.step()
            self.assertTrue(ok, message)
        self.assertEqual(state["robot"], [3, 2])
        d1 = next(device for device in state["devices"] if device["id"] == "D1")
        self.assertTrue(d1["checked"])
        self.assertEqual(state["steps"], 3)
        self.assertEqual(state["target"], "D2")
        self.assertEqual(state["events"], [])

    def test_start_at_target_checks_without_moving(self):
        self.world.robot = [3, 2]
        ok, _, state = self.world.start()
        self.assertTrue(ok)
        self.assertEqual(state["target"], "D1")
        self.assertEqual(state["path"], [[3, 2]])
        ok, _, state = self.world.step()
        self.assertTrue(ok)
        d1 = next(device for device in state["devices"] if device["id"] == "D1")
        self.assertTrue(d1["checked"])
        self.assertEqual(state["steps"], 0)
        self.assertEqual(state["robot"], [3, 2])
        self.assertEqual(state["target"], "D2")

    def test_pause_is_idempotent(self):
        self.world.start()
        ok, _, state = self.world.pause()
        self.assertTrue(ok)
        self.assertEqual(state["mode"], "paused")
        self.assertEqual(sum("暂停" in line for line in state["logs"]), 1)
        before = self.world.snapshot()
        self.world.pause()
        self.assertEqual(self.world.snapshot(), before)

    def test_pause_from_idle_does_not_change_state(self):
        before = self.world.snapshot()
        ok, _, state = self.world.pause()
        self.assertTrue(ok)
        self.assertEqual(state, before)

    def test_running_blocks_manual_move(self):
        self.world.start()
        before = self.world.snapshot()
        ok, message, state = self.world.move("right")
        self.assertFalse(ok)
        self.assertTrue(message)
        self.assertIsNone(state)
        self.assertEqual(self.world.snapshot(), before)

    def test_plan_recomputed_after_obstacle_appears(self):
        self.world.start()
        self.world.obstacles = [[2, 1]]
        ok, message, state = self.world.step()
        self.assertTrue(ok, message)
        self.assertEqual(state["steps"], 1)
        self.assertEqual(state["robot"], [1, 2])
        self.assertEqual(state["target"], "D1")
        self.assertEqual(state["path"][0], [1, 2])
        self.assertEqual(state["path"][-1], [3, 2])
        self.assertNotIn([2, 1], state["path"])

    def test_all_targets_lost_while_running_pauses_safely(self):
        self.world.start()
        self.world.obstacles = [[1, 0], [2, 1], [1, 2], [0, 1]]
        ok, message, state = self.world.step()
        self.assertTrue(ok)
        self.assertEqual(state["mode"], "paused")
        self.assertEqual(state["robot"], [1, 1])
        self.assertEqual(state["steps"], 0)
        self.assertEqual(state["target"], "D1")
        self.assertEqual(state["path"], [])

    def test_fault_device_emits_single_contract_event(self):
        self.world.devices[0]["fault"] = True
        self.world.start()
        state = None
        for _ in range(3):
            ok, message, state = self.world.step()
            self.assertTrue(ok, message)
        self.assertEqual(state["events"], [{
            "id": 1,
            "type": "photo_required", "round_id": 1,
            "category": "device",
            "fire_id": None,
            "device_id": "D1",
            "name": "设备1",
            "x": 3,
            "y": 2,
        }])
        for _ in range(5):
            self.world.step()
        self.assertEqual(len(self.world.snapshot()["events"]), 1)

    def test_normal_devices_emit_no_events(self):
        self.world.start()
        guard = 0
        while self.world.snapshot()["mode"] == "running":
            self.world.step()
            guard += 1
            self.assertLess(guard, 500)
        self.assertEqual(self.world.snapshot()["events"], [])

    def test_multiple_faults_emit_ordered_events_once(self):
        self.world.devices[0]["fault"] = True
        self.world.devices[1]["fault"] = True
        self.world.start()
        guard = 0
        while self.world.snapshot()["mode"] == "running":
            self.world.step()
            guard += 1
            self.assertLess(guard, 500)
        events = self.world.snapshot()["events"]
        self.assertEqual([event["device_id"] for event in events], ["D1", "D2"])
        self.assertEqual([event["id"] for event in events], [1, 2])
        for event in events:
            self.assertEqual(set(event), {"id", "type", "round_id", "category", "fire_id",
                                          "device_id", "name", "x", "y"})
            self.assertEqual(event["category"], "device")
            self.assertIsNone(event["fire_id"])

    def test_events_not_duplicated_after_pause_and_restart(self):
        self.world.devices[0]["fault"] = True
        self.world.start()
        for _ in range(3):
            self.world.step()
        self.assertEqual(len(self.world.snapshot()["events"]), 1)
        self.world.pause()
        self.world.start()
        for _ in range(4):
            self.world.step()
        self.assertEqual(len(self.world.snapshot()["events"]), 1)

    def test_reset_clears_events_and_restarts_event_ids(self):
        self.world.devices[0]["fault"] = True
        self.world.start()
        for _ in range(3):
            self.world.step()
        self.assertEqual(len(self.world.snapshot()["events"]), 1)

        _, _, state = self.world.reset()
        self.assertEqual(state["scene_id"], 2)
        self.assertEqual(state["events"], [])
        self.assertEqual(state["logs"], [])
        self.assertEqual(state["mode"], "idle")
        self.assertEqual(state["steps"], 0)
        self.assertIsNone(state["target"])
        self.assertEqual(state["path"], [])
        self.assertFalse(any(device["checked"] or device["fault"]
                             for device in state["devices"]))

        self.world.devices[0]["fault"] = True
        self.world.start()
        for _ in range(3):
            self.world.step()
        events = self.world.snapshot()["events"]
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["id"], 1)
        self.assertEqual(events[0]["device_id"], "D1")

    def test_start_returned_snapshot_is_independent(self):
        _, _, state = self.world.start()
        state["devices"][0]["checked"] = True
        state["path"].append([9, 9])
        current = self.world.snapshot()
        self.assertFalse(current["devices"][0]["checked"])
        self.assertEqual(current["path"][-1], [3, 2])

    def test_concurrent_start_runs_only_once(self):
        results = []
        threads = [threading.Thread(target=lambda: results.append(self.world.start()))
                   for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
        self.assertEqual(len(results), 4)
        self.assertTrue(all(result[0] for result in results))
        final = self.world.snapshot()
        self.assertEqual(final["mode"], "running")
        self.assertEqual(final["target"], "D1")
        self.assertEqual(sum("已启动" in line for line in final["logs"]), 1)

    def test_concurrent_steps_keep_snapshots_consistent(self):
        self.world.start()
        results = []
        failures = []

        def worker():
            try:
                results.append(self.world.step())
            except Exception as error:  # noqa: BLE001 - 线程异常带回主线程
                failures.append(error)

        threads = [threading.Thread(target=worker) for _ in range(6)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=20)
        self.assertFalse(failures, failures)
        self.assertEqual(len(results), 6)
        for ok, message, state in results:
            self.assertTrue(ok, message)
            self.assertIn(state["mode"], {"running", "paused", "complete"})
            self.assertEqual(state["target"] is None, state["target_kind"] is None)
            if state["path"]:
                self.assertEqual(state["path"][0], state["robot"])
        final = self.world.snapshot()
        self.assertGreaterEqual(final["steps"], 3)
        event_ids = [event["device_id"] for event in final["events"]]
        self.assertEqual(len(event_ids), len(set(event_ids)))


class AutoInspectionHttpTests(unittest.TestCase):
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

    def test_start_success_wrapper_headers_and_state(self):
        status, headers, body = self.post_json("/api/start", {})
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Content-Type"), "application/json; charset=utf-8")
        self.assertEqual(headers.get("Cache-Control"), "no-store")
        self.assertEqual(int(headers.get("Content-Length")), len(body))
        payload = json.loads(body)
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["message"])
        self.assertEqual(payload["state"]["mode"], "running")
        self.assertEqual(payload["state"]["target"], "D1")
        self.assertEqual(payload["state"]["steps"], 0)

    def test_start_requires_empty_json_object(self):
        cases = ({"x": 1}, {"direction": "up"})
        for payload in cases:
            status, _, body = self.post_json("/api/start", payload)
            self.assertEqual(status, 400, payload)
            self.assertEqual(json.loads(body)["ok"], False)
        self.assertEqual(self.world.snapshot()["mode"], "idle")

    def test_invalid_bodies_return_400_for_all_three(self):
        for path in ("/api/start", "/api/pause", "/api/step"):
            for body in (b"", b"{not json", b"[]", b'"x"', b"\xff\xfe"):
                status, _, response = self.request(path, "POST", body,
                                                   "application/json")
                self.assertEqual(status, 400, (path, body))
                self.assertEqual(json.loads(response)["ok"], False)

    def test_body_limits_and_padding_for_start(self):
        status, _, body = self.request("/api/start", "POST", b"x" * 65537,
                                       "application/json")
        self.assertEqual(status, 413)
        self.assertEqual(json.loads(body)["ok"], False)
        self.assertEqual(self.world.snapshot()["mode"], "idle")

        padded = b"{}" + b" " * (65536 - 2)
        status, _, body = self.request("/api/start", "POST", padded,
                                       "application/json")
        self.assertEqual(status, 200, body)
        self.assertEqual(json.loads(body)["state"]["mode"], "running")

    def test_truncated_body_returns_400_without_starting(self):
        raw = self.raw_request(
            b"POST /api/start HTTP/1.1\r\n"
            b"Host: 127.0.0.1\r\n"
            b"Content-Type: application/json\r\n"
            b"Content-Length: 10\r\n"
            b"Connection: close\r\n\r\n"
            b"xx"
        )
        head, _, body = raw.partition(b"\r\n\r\n")
        self.assertTrue(head.startswith(b"HTTP/1.1 400"), head)
        self.assertEqual(json.loads(body)["ok"], False)
        self.assertEqual(self.world.snapshot()["mode"], "idle")

    def test_step_without_controller_returns_409(self):
        status, _, body = self.post_json("/api/step", {})
        self.assertEqual(status, 409)
        payload = json.loads(body)
        self.assertFalse(payload["ok"])
        self.assertNotIn("state", payload)
        self.assertEqual(self.world.snapshot()["mode"], "idle")

    def test_pause_from_idle_succeeds_without_changes(self):
        status, _, body = self.post_json("/api/pause", {})
        self.assertEqual(status, 200)
        payload = json.loads(body)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["state"]["mode"], "idle")
        self.assertEqual(payload["state"]["logs"], [])

    def test_wrong_methods_return_405(self):
        for path in ("/api/start", "/api/pause", "/api/step"):
            status, headers, body = self.request(path, "GET")
            self.assertEqual(status, 405, path)
            self.assertIn("application/json", headers.get("Content-Type"))
            self.assertEqual(json.loads(body)["ok"], False)

    def test_head_start_returns_405_without_body(self):
        status, headers, body = self.request("/api/start", "HEAD")
        self.assertEqual(status, 405)
        self.assertEqual(body, b"")
        self.assertIn("application/json", headers.get("Content-Type"))

    def test_connection_reuse_after_start(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.request("POST", "/api/start", body=b"{}",
                         headers={**guard_headers(self.httpd), "Content-Type": "application/json"})
            first = conn.getresponse()
            self.assertEqual(first.status, 200)
            self.assertTrue(json.loads(first.read())["ok"])

            conn.request("GET", "/api/state")
            second = conn.getresponse()
            self.assertEqual(second.status, 200)
            self.assertEqual(json.loads(second.read())["mode"], "running")
        finally:
            conn.close()

    def test_full_patrol_via_http(self):
        self.assertEqual(self.post_json("/api/start", {})[0], 200)
        guard = 0
        while self.world.snapshot()["mode"] == "running":
            status, _, body = self.post_json("/api/step", {})
            self.assertEqual(status, 200, body)
            self.assertTrue(json.loads(body)["ok"])
            guard += 1
            self.assertLess(guard, 500)
        final = self.world.snapshot()
        self.assertEqual(final["mode"], "complete")
        self.assertTrue(all(device["checked"] for device in final["devices"]))
        self.assertEqual(final["steps"], 48)
        self.assertEqual(final["events"], [])

    def test_unknown_future_path_still_404(self):
        # D10 已实现案件接口；真正未知路径必须 404。
        status, _, body = self.post_json("/api/unknown", {})
        self.assertEqual(status, 404)
        self.assertEqual(json.loads(body)["ok"], False)


if __name__ == "__main__":
    unittest.main()
