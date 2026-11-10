"""D8 验收测试：真实移动轨迹 trail 与 trail_truncated。

覆盖合同第 7 节与 D8 任务单：
- 初始 [START]、仅真实位移追加、往返保留、失败/无位移/编辑/GET 不追加。
- 999/1000/1001 边界、丢弃最旧点、截断后持续 true、reset 恢复。
- 快照深隔离、并发一致性、完整巡检 48 步对应 49 点、真实 HTTP 字段。
"""

import json
from control_test_client import guard_headers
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



class WorldTrailTests(unittest.TestCase):
    def setUp(self):
        self.world = World()

    def test_initial_state_contains_trail_fields(self):
        state = self.world.snapshot()
        self.assertEqual(state["trail"], [[1, 1]])
        self.assertIs(state["trail_truncated"], False)

    def test_manual_moves_append_one_point_each(self):
        for direction in ("right", "down", "right"):
            self.assertTrue(self.world.move(direction)[0])
        state = self.world.snapshot()
        self.assertEqual(state["steps"], 3)
        self.assertEqual(state["trail"], [[1, 1], [2, 1], [2, 2], [3, 2]])
        self.assertEqual(state["trail"][-1], state["robot"])
        self.assertEqual(len(state["trail"]), state["steps"] + 1)
        self.assertFalse(state["trail_truncated"])

    def test_backtracking_positions_are_kept(self):
        self.world.move("right")
        self.world.move("left")
        self.assertEqual(self.world.snapshot()["trail"], [[1, 1], [2, 1], [1, 1]])

    def test_failed_move_does_not_append_or_change_state(self):
        self.world.obstacle(2, 1)
        before = self.world.snapshot()
        ok, _, _ = self.world.move("right")
        self.assertFalse(ok)
        self.assertEqual(self.world.snapshot(), before)

    def test_running_move_rejected_does_not_append(self):
        self.world.start()
        before = self.world.snapshot()
        self.assertFalse(self.world.move("right")[0])
        self.assertEqual(self.world.snapshot(), before)
        self.assertEqual(self.world.snapshot()["trail"], [[1, 1]])

    def test_start_and_pause_do_not_append(self):
        self.world.start()
        self.world.pause()
        state = self.world.snapshot()
        self.assertEqual(state["trail"], [[1, 1]])
        self.assertEqual(state["steps"], 0)

    def test_automatic_steps_append_one_point_per_move(self):
        self.world.start()
        for _ in range(5):
            self.world.step()
            state = self.world.snapshot()
            self.assertEqual(len(state["trail"]), state["steps"] + 1)
            self.assertEqual(state["trail"][-1], state["robot"])
        trail = self.world.snapshot()["trail"]
        for first, second in zip(trail, trail[1:]):
            self.assertEqual(abs(first[0] - second[0]) + abs(first[1] - second[1]), 1)

    def test_zero_step_observation_does_not_append(self):
        self.world.robot = [3, 3]
        before_len = len(self.world.snapshot()["trail"])
        self.world.fire(3, 2)
        self.world.start()
        state = self.world.step()[2]
        self.assertTrue(state["fires"][0]["observed"])
        self.assertEqual(state["steps"], 0)
        self.assertEqual(len(state["trail"]), before_len)
        self.assertEqual(state["trail"], [[1, 1]])

    def test_device_check_step_appends_only_for_movement(self):
        self.world.start()
        guard = 0
        while not self.world.snapshot()["devices"][0]["checked"] and guard < 50:
            self.world.step()
            guard += 1
        state = self.world.snapshot()
        self.assertTrue(state["devices"][0]["checked"])
        self.assertEqual(len(state["trail"]), state["steps"] + 1)

    def test_edits_and_get_do_not_append(self):
        before = self.world.snapshot()["trail"]
        self.world.fire(3, 2)
        self.world.obstacle(2, 2)
        self.world.fault("D1")
        self.world.snapshot()
        self.world.snapshot()
        self.assertEqual(self.world.snapshot()["trail"], before)
        self.assertEqual(self.world.snapshot()["steps"], 0)

    def test_snapshot_is_deeply_isolated(self):
        first = self.world.snapshot()
        first["trail"][0][0] = 99
        first["trail"].append([9, 9])
        second = self.world.snapshot()
        self.assertEqual(second["trail"], [[1, 1]])
        self.assertIsNot(first["trail"], second["trail"])
        self.assertIsNot(first["trail"][0], second["trail"][0])

    def _oscillate(self, moves):
        for index in range(moves):
            direction = "right" if index % 2 == 0 else "left"
            self.assertTrue(self.world.move(direction)[0])

    def test_exactly_1000_points_is_not_truncated(self):
        self._oscillate(999)
        state = self.world.snapshot()
        self.assertEqual(len(state["trail"]), 1000)
        self.assertFalse(state["trail_truncated"])
        self.assertEqual(state["trail"][0], [1, 1])
        self.assertEqual(state["trail"][-1], state["robot"])

    def test_1001st_point_drops_oldest_and_stays_truncated(self):
        self._oscillate(999)
        self.world.move("left")  # 第 1000 次位移，追加第 1001 点
        state = self.world.snapshot()
        self.assertEqual(len(state["trail"]), 1000)
        self.assertTrue(state["trail_truncated"])
        self.assertEqual(state["trail"][0], [2, 1])  # 原始 START 已被丢弃
        self.assertEqual(state["trail"][-1], [1, 1])

        self.world.move("right")
        state = self.world.snapshot()
        self.assertEqual(len(state["trail"]), 1000)
        self.assertTrue(state["trail_truncated"])
        self.assertEqual(state["trail"][0], [1, 1])
        self.assertEqual(state["trail"][-1], [2, 1])

    def test_reset_restores_trail_and_can_record_again(self):
        lock = self.world._lock
        self.world.move("right")
        self.world.move("right")
        ok, _, state = self.world.reset()
        self.assertTrue(ok)
        self.assertIs(self.world._lock, lock)
        self.assertEqual(state["scene_id"], 2)
        self.assertEqual(state["trail"], [[1, 1]])
        self.assertFalse(state["trail_truncated"])

        self.world.move("down")
        state = self.world.snapshot()
        self.assertEqual(state["trail"], [[1, 1], [1, 2]])

    def test_full_patrol_has_73_points_and_48_steps(self):
        self.world.start()
        guard = 0
        while self.world.snapshot()["mode"] == "running" and guard < 500:
            self.world.step()
            guard += 1
        state = self.world.snapshot()
        self.assertEqual(state["mode"], "complete")
        self.assertEqual(state["steps"], 48)
        self.assertEqual(len(state["trail"]), 49)
        self.assertFalse(state["trail_truncated"])
        self.assertEqual(state["trail"][0], [1, 1])
        self.assertEqual(state["trail"][-1], state["robot"])
        self.assertTrue(all(device["checked"] for device in state["devices"]))
        for first, second in zip(state["trail"], state["trail"][1:]):
            self.assertEqual(abs(first[0] - second[0]) + abs(first[1] - second[1]), 1)

    def test_mixed_manual_and_auto_moves_keep_consistency(self):
        self.world.move("right")
        self.world.move("right")
        self.world.start()
        guard = 0
        while self.world.snapshot()["mode"] == "running" and guard < 500:
            self.world.step()
            guard += 1
        state = self.world.snapshot()
        self.assertEqual(len(state["trail"]), state["steps"] + 1)
        self.assertEqual(state["trail"][-1], state["robot"])
        self.assertFalse(state["trail_truncated"])

    def test_concurrent_manual_moves_are_consistent(self):
        results = []

        def worker():
            results.append(self.world.move("right")[0])

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=20)
        self.assertEqual(results.count(True), 8)
        state = self.world.snapshot()
        self.assertEqual(state["steps"], 8)
        self.assertEqual(len(state["trail"]), 9)
        self.assertEqual(state["trail"][-1], state["robot"])
        self.assertFalse(state["trail_truncated"])

    def test_concurrent_steps_are_consistent(self):
        self.world.start()
        failures = []

        def worker():
            try:
                self.world.step()
            except Exception as error:  # noqa: BLE001
                failures.append(error)

        threads = [threading.Thread(target=worker) for _ in range(6)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=20)
        self.assertFalse(failures, failures)
        state = self.world.snapshot()
        self.assertEqual(state["steps"], 6)
        self.assertEqual(len(state["trail"]), 7)
        self.assertEqual(state["trail"][-1], state["robot"])


class TrailHttpTests(unittest.TestCase):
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

    def test_state_and_successful_post_include_trail(self):
        status, _, body = self.request("/api/state")
        self.assertEqual(status, 200)
        state = json.loads(body)
        self.assertEqual(state["trail"], [[1, 1]])
        self.assertFalse(state["trail_truncated"])

        status, _, body = self.post_json("/api/move", {"direction": "right"})
        self.assertEqual(status, 200)
        state = json.loads(body)["state"]
        self.assertEqual(state["trail"], [[1, 1], [2, 1]])
        self.assertFalse(state["trail_truncated"])
        self.assertEqual(state["steps"], 1)

        status, _, body = self.request("/api/state")
        self.assertEqual(json.loads(body)["trail"], [[1, 1], [2, 1]])

    def test_failed_move_does_not_append_over_http(self):
        self.post_json("/api/obstacle", {"x": 2, "y": 1})
        before = self.world.snapshot()
        status, _, body = self.post_json("/api/move", {"direction": "right"})
        self.assertEqual(status, 400)
        self.assertEqual(json.loads(body)["ok"], False)
        self.assertEqual(self.world.snapshot(), before)
        self.assertEqual(self.world.snapshot()["trail"], [[1, 1]])

    def test_reset_over_http_restores_trail(self):
        self.post_json("/api/move", {"direction": "right"})
        status, _, body = self.post_json("/api/reset", {})
        self.assertEqual(status, 200)
        state = json.loads(body)["state"]
        self.assertEqual(state["scene_id"], 2)
        self.assertEqual(state["trail"], [[1, 1]])
        self.assertFalse(state["trail_truncated"])


if __name__ == "__main__":
    unittest.main()
