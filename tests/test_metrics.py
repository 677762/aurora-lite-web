"""D9 验收测试：metrics 派生值与 replans 计数。

覆盖合同第 8 节与 D9 任务单：
- steps/devices/completion/fires 全部由权威状态派生，与顶层字段一致。
- replans 只在成功火点/随机火点/障碍编辑实际改变 (target_kind, target, path) 时 +1。
- start/step/手动移动/pause/fault/GET/失败操作不增加 replans。
- reset 恢复全部指标且保留锁；快照隔离；并发与真实 HTTP 一致性。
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



def plan_signature(state):
    return (state["target_kind"], state["target"], state["path"])


def run_to_complete(world, limit=500):
    guard = 0
    while world.snapshot()["mode"] == "running" and guard < limit:
        world.step()
        guard += 1


class MetricsInitialTests(unittest.TestCase):
    def setUp(self):
        self.world = World()

    def test_initial_metrics_exact(self):
        metrics = self.world.snapshot()["metrics"]
        self.assertEqual(metrics, {
            "steps": 0,
            "devices_checked": 0,
            "devices_total": 4,
            "completion_pct": 0,
            "fires_active": 0,
            "fire_photos_requested": 0,
            "replans": 0,
        })
        for value in metrics.values():
            self.assertIsInstance(value, int)
            self.assertFalse(isinstance(value, bool))

    def test_metrics_steps_matches_top_level(self):
        self.world.move("right")
        self.world.move("down")
        state = self.world.snapshot()
        self.assertEqual(state["metrics"]["steps"], state["steps"])
        self.assertEqual(state["metrics"]["steps"], 2)

    def test_failed_and_zero_step_do_not_increase_steps(self):
        self.world.obstacle(2, 1)
        before = self.world.snapshot()["metrics"]
        self.assertFalse(self.world.move("right")[0])
        self.assertEqual(self.world.snapshot()["metrics"], before)

        self.world.robot = [3, 3]
        self.world.fire(3, 2)
        self.world.start()
        self.world.step()
        state = self.world.snapshot()
        self.assertEqual(state["steps"], 0)
        self.assertEqual(state["metrics"]["steps"], 0)


class MetricsDeviceTests(unittest.TestCase):
    def setUp(self):
        self.world = World()

    def test_devices_checked_and_completion_rate(self):
        self.assertEqual(self.world.snapshot()["metrics"]["completion_pct"], 0)
        self.world.start()
        guard = 0
        while not self.world.snapshot()["devices"][0]["checked"] and guard < 50:
            self.world.step()
            guard += 1
        metrics = self.world.snapshot()["metrics"]
        self.assertEqual(metrics["devices_checked"], 1)
        self.assertEqual(metrics["devices_total"], 4)
        self.assertEqual(metrics["completion_pct"], 25)

        run_to_complete(self.world)
        metrics = self.world.snapshot()["metrics"]
        self.assertEqual(metrics["devices_checked"], 4)
        self.assertEqual(metrics["completion_pct"], 100)

    def test_no_devices_completion_is_100(self):
        self.world.devices = []
        metrics = self.world.snapshot()["metrics"]
        self.assertEqual(metrics["devices_total"], 0)
        self.assertEqual(metrics["devices_checked"], 0)
        self.assertEqual(metrics["completion_pct"], 100)
        self.assertEqual(self.world.start()[2]["mode"], "complete")


class MetricsFireTests(unittest.TestCase):
    def setUp(self):
        self.world = World()

    def test_fire_counts_follow_current_fires(self):
        self.world.fire(3, 2)
        metrics = self.world.snapshot()["metrics"]
        self.assertEqual(metrics["fires_active"], 1)
        self.assertEqual(metrics["fire_photos_requested"], 0)

        self.world.robot = [3, 1]
        self.world.start()
        self.world.step()
        state = self.world.snapshot()
        self.assertTrue(state["fires"][0]["observed"])
        self.assertEqual(state["metrics"]["fires_active"], 1)
        self.assertEqual(state["metrics"]["fire_photos_requested"], 1)

        self.world.fire(3, 2)
        state = self.world.snapshot()
        self.assertEqual(state["fires"], [])
        self.assertEqual(state["metrics"]["fires_active"], 0)
        self.assertEqual(state["metrics"]["fire_photos_requested"], 0)

    def test_device_event_is_not_a_fire_photo(self):
        self.world.fault("D1")
        self.world.start()
        run_to_complete(self.world)
        state = self.world.snapshot()
        self.assertEqual([event["category"] for event in state["events"]], ["device"])
        self.assertEqual(state["metrics"]["fire_photos_requested"], 0)
        self.assertEqual(state["metrics"]["fires_active"], 0)


class MetricsReplanTests(unittest.TestCase):
    def setUp(self):
        self.world = World()

    def metrics(self):
        return self.world.snapshot()["metrics"]

    def test_fire_add_and_remove_change_plan_once_each(self):
        self.assertEqual(self.metrics()["replans"], 0)
        self.world.fire(3, 2)
        self.assertEqual(self.metrics()["replans"], 1)

        self.world.fire(14, 9)  # 目标仍是 F1，计划未变
        self.assertEqual(self.metrics()["replans"], 1)

        self.world.fire(14, 9)  # 移除未使用的 F2，计划未变
        self.assertEqual(self.metrics()["replans"], 1)

        self.world.fire(3, 2)  # 移除目标 F1，计划改变
        self.assertEqual(self.metrics()["replans"], 2)

    def test_obstacle_only_counts_when_plan_changes(self):
        self.world.start()
        self.assertEqual(self.metrics()["replans"], 0)
        before = self.world.snapshot()

        self.world.obstacle(10, 5)  # 远离当前计划
        after = self.world.snapshot()
        self.assertEqual(plan_signature(before), plan_signature(after))
        self.assertEqual(self.metrics()["replans"], 0)

        next_cell = after["path"][1]
        self.world.obstacle(next_cell[0], next_cell[1])
        self.assertEqual(self.metrics()["replans"], 1)

        self.world.obstacle(next_cell[0], next_cell[1])  # 移除，路线恢复
        self.assertEqual(self.metrics()["replans"], 2)

    def test_random_fire_counts_once(self):
        class FirstChoice:
            def choice(self, sequence):
                return list(sequence)[0]

        self.world.random_fire(rng=FirstChoice())
        self.assertEqual(self.metrics()["replans"], 1)

    def test_running_edit_counts_once_not_per_bfs(self):
        self.world.start()
        before = self.world.snapshot()
        self.world.fire(3, 2)
        after = self.world.snapshot()
        self.assertNotEqual(plan_signature(before), plan_signature(after))
        self.assertEqual(after["metrics"]["replans"], 1)

    def test_scripted_edits_match_plan_signature_changes(self):
        world = World()
        world.start()
        sequence = [((3, 2), "fire"), ((7, 4), "obstacle"), ((3, 2), "fire"),
                    ((7, 4), "obstacle"), ((14, 9), "fire"), ((14, 9), "fire")]
        expected = 0
        for (x, y), kind in sequence:
            before = plan_signature(world.snapshot())
            if kind == "fire":
                ok = world.fire(x, y)[0]
            else:
                ok = world.obstacle(x, y)[0]
            self.assertTrue(ok, (x, y, kind))
            after = plan_signature(world.snapshot())
            if after != before:
                expected += 1
            self.assertEqual(world.snapshot()["metrics"]["replans"], expected,
                             (x, y, kind))

    def test_non_replans_operations_do_not_increment(self):
        self.world.start()
        self.assertTrue(self.world.pause()[0])
        self.assertEqual(self.metrics()["replans"], 0)
        self.world.start()
        self.world.step()
        self.world.pause()
        self.world.move("down")
        self.world.fault("D1")
        self.world.fault("D1")
        self.world.snapshot()
        self.assertEqual(self.metrics()["replans"], 0)

        before = self.world.snapshot()
        self.assertFalse(self.world.fire(6, 2)[0])
        self.assertFalse(self.world.obstacle(6, 2)[0])
        self.assertFalse(self.world.fault("D9")[0])
        self.assertEqual(self.world.snapshot(), before)

    def test_complete_edit_without_plan_change_does_not_count(self):
        for device in self.world.devices:
            device["checked"] = True
        self.world.start()
        self.assertEqual(self.metrics()["replans"], 0)
        self.world.obstacle(10, 5)
        self.assertEqual(self.metrics()["replans"], 0)


class MetricsResetTests(unittest.TestCase):
    def test_reset_restores_metrics_and_lock(self):
        world = World()
        lock = world._lock
        world.move("right")
        world.fire(3, 2)
        world.obstacle(2, 2)
        world.fault("D1")
        self.assertGreater(world.snapshot()["metrics"]["steps"], 0)
        self.assertGreater(world.snapshot()["metrics"]["replans"], 0)

        ok, _, state = world.reset()
        self.assertTrue(ok)
        self.assertIs(world._lock, lock)
        self.assertEqual(state["scene_id"], 2)
        self.assertEqual(state["metrics"], {
            "steps": 0,
            "devices_checked": 0,
            "devices_total": 4,
            "completion_pct": 0,
            "fires_active": 0,
            "fire_photos_requested": 0,
            "replans": 0,
        })
        self.assertEqual(state["trail"], [[1, 1]])

    def test_metrics_snapshot_is_isolated(self):
        world = World()
        first = world.snapshot()
        first["metrics"]["steps"] = 99
        first["metrics"]["replans"] = 99
        second = world.snapshot()
        self.assertEqual(second["metrics"]["steps"], 0)
        self.assertEqual(second["metrics"]["replans"], 0)
        self.assertIsNot(first["metrics"], second["metrics"])

    def test_concurrent_edits_and_steps_keep_metrics_consistent(self):
        world = World()
        world.start()
        results = []
        failures = []

        def editor():
            try:
                results.append(world.obstacle(2, 2)[2])
            except Exception as error:  # noqa: BLE001
                failures.append(error)

        def stepper():
            try:
                results.append(world.step()[2])
            except Exception as error:  # noqa: BLE001
                failures.append(error)

        threads = [threading.Thread(target=editor), threading.Thread(target=editor),
                   threading.Thread(target=stepper), threading.Thread(target=stepper),
                   threading.Thread(target=stepper)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=20)
        self.assertFalse(failures, failures)
        for state in results:
            metrics = state["metrics"]
            self.assertEqual(metrics["steps"], state["steps"])
            self.assertEqual(metrics["devices_checked"],
                             sum(1 for device in state["devices"] if device["checked"]))
            expected_pct = (100 if not state["devices"] else
                            round(100 * metrics["devices_checked"] / len(state["devices"])))
            self.assertEqual(metrics["completion_pct"], expected_pct)
            self.assertEqual(metrics["fires_active"], len(state["fires"]))
            self.assertEqual(metrics["fire_photos_requested"],
                             sum(1 for fire in state["fires"] if fire["observed"]))
            self.assertGreaterEqual(metrics["replans"], 0)


class MetricsHttpTests(unittest.TestCase):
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

    def test_get_and_successful_posts_carry_metrics(self):
        status, _, body = self.request("/api/state")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["metrics"]["devices_total"], 4)

        for path, payload in (
                ("/api/move", {"direction": "right"}),
                ("/api/start", {}),
                ("/api/fault", {"device_id": "D2"}),
                ("/api/fire", {"x": 3, "y": 2}),
                ("/api/obstacle", {"x": 10, "y": 5}),
                ("/api/reset", {})):
            status, _, body = self.post_json(path, payload)
            self.assertEqual(status, 200, path)
            self.assertIn("metrics", json.loads(body)["state"], path)

    def test_failed_request_does_not_change_metrics(self):
        before = self.world.snapshot()
        status, _, _ = self.post_json("/api/fire", {"x": 6, "y": 2})
        self.assertEqual(status, 400)
        status, _, _ = self.post_json("/api/move", {"direction": "up"})
        self.assertEqual(status, 200)  # 合法移动
        status, _, _ = self.post_json("/api/move", {"direction": "nope"})
        self.assertEqual(status, 400)
        self.assertEqual(self.world.snapshot()["metrics"]["replans"],
                         before["metrics"]["replans"])

    def test_full_patrol_metrics(self):
        self.post_json("/api/start", {})
        guard = 0
        while self.world.snapshot()["mode"] == "running" and guard < 200:
            self.post_json("/api/step", {})
            guard += 1
        state = self.world.snapshot()
        self.assertEqual(state["steps"], 48)
        self.assertEqual(len(state["trail"]), 49)
        self.assertEqual(state["metrics"]["steps"], 48)
        self.assertEqual(state["metrics"]["devices_checked"], 4)
        self.assertEqual(state["metrics"]["completion_pct"], 100)
        self.assertEqual(state["metrics"]["replans"], 0)


if __name__ == "__main__":
    unittest.main()
