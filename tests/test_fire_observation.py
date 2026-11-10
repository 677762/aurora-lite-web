"""D5 验收测试：火情编辑、随机火点、优先规划与安全观察。

覆盖合同第 2—5、11 节与 D5 任务单：
- /api/fire 严格参数、切换增删、ID 不复用；/api/random-fire 候选集合与无候选。
- 按检查点顺序处理火情；安全邻格按 (y,x) 决胜；当前点不可达等待。
- 观察事件结构与混合编号；observed 火仍禁行；start/编辑/GET/手动移动不观察。
- 编辑后即时重规划与模式转换；complete 需本轮检查完成且实际返程；已过点新火情下轮处理。
- HTTP 校验、边界、错误方法与既有请求体/HEAD/keep-alive 行为。
"""

import json
from control_test_client import guard_headers
import random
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
ROBOT_LIST = {(1, 1)}


def candidate_cells(world):
    """Independent expectation: default/custom checkpoint cells minus blockers."""
    occupied = {tuple(cell) for cell in world.walls + world.obstacles}
    occupied.add(tuple(world.robot))
    occupied |= {(fire["x"], fire["y"]) for fire in world.fires}
    return sorted({(d["x"], d["y"]) for d in world.devices} - occupied,
                  key=lambda cell: (cell[1], cell[0]))


def checkpoint_at(world, x, y):
    """A pending first checkpoint for geometry tests; later anchors follow it.

    Fixed-order production scenes are covered by test_patrol_cycles. No checked
    point is made a priority fire target: observation must be its ordered visit.
    """
    if not any((d["x"], d["y"]) == (x, y) for d in world.devices):
        identifier = "T0" if not any(d["id"] == "T0" for d in world.devices) else f"T{len(world.devices)+1}"
        world.devices.append(dict(id=identifier, name="测试检查点", x=x, y=y, checked=False, fault=False))


class FirstChoice:
    """可控随机源：记录候选集合并固定选择第一个。"""

    def __init__(self):
        self.seen = []

    def choice(self, sequence):
        candidates = list(sequence)
        self.seen.append(candidates)
        return candidates[0]


class WorldFireEditingTests(unittest.TestCase):
    def setUp(self):
        self.world = World()

    def test_add_and_remove_toggle_and_ids_are_not_reused(self):
        ok, message, state = self.world.fire(3, 2)
        self.assertTrue(ok, message)
        self.assertEqual(state["fires"], [{"id": "F1", "x": 3, "y": 2, "observed": False}])
        self.assertTrue(any("火情" in line for line in state["logs"]))

        ok, message, state = self.world.fire(3, 2)
        self.assertTrue(ok)
        self.assertEqual(state["fires"], [])
        self.assertTrue(any("清除" in line for line in state["logs"]))

        ok, _, state = self.world.fire(3, 2)
        self.assertTrue(ok)
        self.assertEqual(state["fires"][0]["id"], "F2")

    def test_invalid_fire_cells_are_rejected_without_change(self):
        self.world.obstacles.append([2, 1])
        for x, y in ((True, 4), (5, False), (5.0, 4), ("5", 4), (-1, 0),
                     (18, 0), (0, 12), (6, 2), (2, 1), (1, 1), (5, 4)):
            before = self.world.snapshot()
            ok, message, state = self.world.fire(x, y)
            self.assertFalse(ok, (x, y))
            self.assertTrue(message)
            self.assertIsNone(state)
            self.assertEqual(self.world.snapshot(), before, (x, y))

    def test_empty_start_cell_is_not_a_checkpoint_after_robot_leaves(self):
        self.assertTrue(self.world.move("right")[0])
        ok, _, state = self.world.fire(1, 1)
        self.assertFalse(ok)
        self.assertIsNone(state)
        self.assertEqual(self.world.snapshot()["fires"], [])

    def test_random_fire_uses_exact_candidate_set(self):
        stub = FirstChoice()
        ok, _, state = self.world.random_fire(rng=stub)
        self.assertTrue(ok)
        self.assertEqual(stub.seen[0], candidate_cells(World()))
        self.assertEqual(len(state["fires"]), 1)
        self.assertEqual((state["fires"][0]["x"], state["fires"][0]["y"]), stub.seen[0][0])

    def test_random_fire_excludes_existing_fire_and_never_removes(self):
        self.world.fire(3, 2)
        stub = FirstChoice()
        ok, _, state = self.world.random_fire(rng=stub)
        self.assertTrue(ok)
        self.assertIn((3, 2), [(f["x"], f["y"]) for f in state["fires"]])
        self.assertNotIn((3, 2), stub.seen[0])
        self.assertEqual(len(state["fires"]), 2)

    def test_random_fire_without_candidates_returns_error_and_keeps_state(self):
        for x, y in sorted(DEVICE_CELLS):
            self.assertTrue(self.world.fire(x, y)[0])
        self.assertEqual(candidate_cells(self.world), [])
        before = self.world.snapshot()
        ok, message, state = self.world.random_fire(rng=FirstChoice())
        self.assertFalse(ok)
        self.assertTrue(message)
        self.assertIsNone(state)
        self.assertEqual(self.world.snapshot(), before)


class WorldFirePlanningTests(unittest.TestCase):
    def setUp(self):
        self.world = World()

    def test_first_checkpoint_fire_keeps_its_order_even_if_farther(self):
        checkpoint_at(self.world, 10, 1)
        self.world.fire(10, 1)
        ok, _, state = self.world.start()
        self.assertTrue(ok)
        self.assertEqual(state["mode"], "running")
        self.assertEqual(state["target"], "F1")
        self.assertEqual(state["target_kind"], "fire")
        self.assertEqual(state["steps"], 0)
        self.assertFalse(state["fires"][0]["observed"])

    def test_checkpoint_order_overrides_fire_id_order(self):
        self.world.fires = [
            {"id": "F10", "x": 1, "y": 3, "observed": False},
            {"id": "F2", "x": 3, "y": 1, "observed": False},
        ]
        self.world.devices = [dict(id="D1", name="一", x=1, y=3, checked=False, fault=False),
                              dict(id="D2", name="二", x=3, y=1, checked=False, fault=False)]
        ok, _, state = self.world.start()
        self.assertTrue(ok)
        self.assertEqual(state["target"], "F10")

    def test_fire_neighbor_tie_breaks_by_y_then_x(self):
        self.world.robot = [8, 6]
        checkpoint_at(self.world, 7, 5)
        self.world.fire(7, 5)
        ok, _, state = self.world.start()
        self.assertTrue(ok)
        self.assertEqual(state["path"][-1], [8, 5])

    def test_fire_neighbor_blocked_by_obstacle_or_other_fire(self):
        self.world.robot = [8, 6]
        self.world.obstacles.append([8, 5])
        checkpoint_at(self.world, 7, 5)
        self.world.fire(7, 5)
        state = self.world.start()[2]
        self.assertEqual(state["path"][-1], [7, 6])

        other = World()
        other.robot = [7, 7]
        other.fires = [
            {"id": "F1", "x": 7, "y": 5, "observed": False},
            {"id": "F2", "x": 8, "y": 5, "observed": False},
        ]
        checkpoint_at(other, 7, 5)
        state = other.start()[2]
        self.assertEqual(state["target"], "F1")
        self.assertEqual(state["path"][-1], [7, 6])
        self.assertNotIn([8, 5], state["path"])

    def test_unreachable_fire_pauses_with_smallest_id(self):
        self.world.obstacles = [[5, 4], [6, 5], [5, 6], [4, 5]]
        checkpoint_at(self.world, 5, 5)
        self.world.fire(5, 5)
        # Only this ordered checkpoint is pending; its safe neighbors are blocked.
        for device in self.world.devices:
            device["checked"] = device["id"] != "T0"
        ok, message, state = self.world.start()
        self.assertTrue(ok)
        self.assertEqual(state["mode"], "paused")
        self.assertEqual(state["target"], "F1")
        self.assertEqual(state["target_kind"], "fire")
        self.assertEqual(state["path"], [])
        self.assertEqual(state["steps"], 0)
        self.assertTrue(any("不可达" in line for line in state["logs"]))

    def test_remaining_unreachable_fire_pauses_after_reachable_one(self):
        self.world.fires = [
            {"id": "F1", "x": 2, "y": 2, "observed": False},
            {"id": "F2", "x": 5, "y": 5, "observed": False},
        ]
        self.world.obstacles = [[5, 4], [6, 5], [5, 6], [4, 5]]
        self.world.devices = [dict(id="D1", name="一", x=2, y=2, checked=False, fault=False),
                              dict(id="D2", name="二", x=5, y=5, checked=False, fault=False)]
        self.world.start()
        ok, _, state = self.world.step()
        self.assertTrue(ok)
        self.assertTrue(state["fires"][0]["observed"])
        self.assertEqual(state["steps"], 1)
        self.assertEqual(state["mode"], "paused")
        self.assertEqual(state["target"], "F2")
        self.assertEqual(state["path"], [])

    def test_observed_fire_still_blocks_movement(self):
        self.world.robot = [5, 6]
        checkpoint_at(self.world, 5, 5)
        self.world.fire(5, 5)
        self.world.start()
        state = self.world.step()[2]
        self.assertTrue(state["fires"][0]["observed"])
        self.assertFalse(self.world.is_walkable(5, 5))
        self.world.pause()
        self.assertFalse(self.world.move("up")[0])

    def test_start_and_edits_do_not_observe(self):
        checkpoint_at(self.world, 5, 5)
        self.world.fire(5, 5)
        state = self.world.start()[2]
        self.assertFalse(state["fires"][0]["observed"])
        self.assertEqual(state["events"], [])
        self.world.snapshot()
        checkpoint_at(self.world, 7, 7)
        state = self.world.fire(7, 7)[2]
        self.assertFalse(any(fire["observed"] for fire in state["fires"]))
        self.assertEqual(state["events"], [])

    def test_manual_move_does_not_observe(self):
        checkpoint_at(self.world, 5, 5)
        self.world.fire(5, 5)
        ok, _, state = self.world.move("right")
        self.assertTrue(ok)
        self.assertFalse(state["fires"][0]["observed"])
        self.assertEqual(state["events"], [])


class WorldObservationTests(unittest.TestCase):
    def setUp(self):
        self.world = World()

    def test_safe_neighbor_observation_event_shape(self):
        self.world.robot = [5, 6]
        checkpoint_at(self.world, 5, 5)
        self.world.fire(5, 5)
        start_state = self.world.start()[2]
        self.assertEqual(start_state["path"], [[5, 6]])
        self.assertEqual(start_state["steps"], 0)
        ok, message, state = self.world.step()
        self.assertTrue(ok, message)
        self.assertTrue(state["fires"][0]["observed"])
        self.assertEqual(state["steps"], 0)
        self.assertEqual(state["robot"], [5, 6])
        self.assertEqual(state["events"], [{
            "id": 1,
            "type": "photo_required", "round_id": 1,
            "category": "fire",
            "fire_id": "F1",
            "device_id": None,
            "name": "火情 F1",
            "x": 5,
            "y": 5,
        }])

    def test_observation_event_is_unique(self):
        self.world.robot = [5, 6]
        checkpoint_at(self.world, 5, 5)
        self.world.fire(5, 5)
        self.world.start()
        self.world.step()
        for _ in range(5):
            if self.world.snapshot()["mode"] == "running":
                self.world.step()
        self.assertEqual(len(self.world.snapshot()["events"]), 1)

    def test_clearing_observed_fire_keeps_events_and_uses_new_id(self):
        self.world.robot = [5, 6]
        checkpoint_at(self.world, 5, 5)
        self.world.fire(5, 5)
        self.world.start()
        self.world.step()
        events = self.world.snapshot()["events"]
        self.assertEqual(len(events), 1)

        checkpoint_at(self.world, 5, 5)
        ok, _, state = self.world.fire(5, 5)
        self.assertTrue(ok)
        self.assertEqual(state["fires"], [])
        self.assertEqual(state["events"], events)

        checkpoint_at(self.world, 5, 5)
        ok, _, state = self.world.fire(5, 5)
        self.assertTrue(ok)
        self.assertEqual(state["fires"][0]["id"], "F2")

    def test_step_takes_one_cell_and_observes_only_target(self):
        self.world.devices = [dict(id="D1", name="一", x=5, y=5, checked=False, fault=False),
                              dict(id="D2", name="二", x=10, y=10, checked=False, fault=False)]
        self.world.fires = [
            {"id": "F1", "x": 5, "y": 5, "observed": False},
            {"id": "F2", "x": 10, "y": 10, "observed": False},
        ]
        self.world.start()
        steps = 0
        while not self.world.snapshot()["fires"][0]["observed"] and steps < 50:
            before = self.world.snapshot()["robot"]
            state = self.world.step()[2]
            self.assertLessEqual(abs(state["robot"][0] - before[0])
                                 + abs(state["robot"][1] - before[1]), 1)
            steps += 1
        state = self.world.snapshot()
        self.assertTrue(state["fires"][0]["observed"])
        self.assertFalse(state["fires"][1]["observed"])
        self.assertEqual(sum(event["category"] == "fire" for event in state["events"]), 1)

    def test_fire_and_device_events_share_increasing_ids(self):
        self.world.devices[0]["fault"] = True
        checkpoint_at(self.world, 10, 1)
        self.world.fire(10, 1)
        self.world.start()
        guard = 0
        while self.world.snapshot()["mode"] == "running" and guard < 500:
            self.world.step()
            guard += 1
        events = self.world.snapshot()["events"]
        self.assertEqual([event["id"] for event in events], [1, 2])
        self.assertEqual([event["category"] for event in events], ["fire", "device"])
        self.assertEqual(events[0]["device_id"], None)
        self.assertEqual(events[1]["fire_id"], None)

    def test_complete_requires_devices_checked_and_fires_observed(self):
        for device in self.world.devices:
            device["checked"] = True
        checkpoint_at(self.world, 5, 5)
        self.world.fire(5, 5)
        state = self.world.start()[2]
        self.assertEqual(state["mode"], "running")
        self.assertEqual(state["target"], "F1")
        guard = 0
        while self.world.snapshot()["mode"] == "running" and guard < 100:
            self.world.step()
            guard += 1
        final = self.world.snapshot()
        self.assertEqual(final["mode"], "complete")
        self.assertTrue(final["fires"][0]["observed"])


class WorldFireEditTransitionTests(unittest.TestCase):
    def setUp(self):
        self.world = World()

    def test_running_add_fire_on_path_replans_without_moving(self):
        self.world.start()
        self.assertEqual(self.world.snapshot()["target"], "D1")
        checkpoint_at(self.world, 2, 1)
        ok, _, state = self.world.fire(2, 1)
        self.assertTrue(ok)
        self.assertEqual(state["mode"], "running")
        self.assertEqual(state["target"], "F1")
        self.assertEqual(state["target_kind"], "fire")
        self.assertEqual(state["path"], [[1, 1]])
        self.assertEqual(state["steps"], 0)

        state = self.world.step()[2]
        self.assertTrue(state["fires"][0]["observed"])
        self.assertEqual(state["steps"], 0)

    def test_running_remove_target_fire_replans_to_device(self):
        checkpoint_at(self.world, 5, 5)
        self.world.fire(5, 5)
        self.world.start()
        self.assertEqual(self.world.snapshot()["target"], "F1")
        checkpoint_at(self.world, 5, 5)
        ok, _, state = self.world.fire(5, 5)
        self.assertTrue(ok)
        self.assertEqual(state["mode"], "running")
        self.assertEqual(state["target_kind"], "device")
        # Clearing the fire keeps its current ordered checkpoint pending.
        self.assertEqual(state["target"], "T0")
        self.assertEqual(state["path"][-1], [5, 5])
        self.assertEqual(state["steps"], 0)
        self.assertFalse(any(d["checked"] for d in state["devices"]))

    def test_complete_plus_new_fire_requires_start(self):
        # This scenario means final completion, not a cycle awaiting another round.
        self.world.configure_patrol("single", 1, "first_start", 25, 6)
        for device in self.world.devices:
            device["checked"] = True
        self.world.start()
        self.assertEqual(self.world.snapshot()["mode"], "complete")
        checkpoint_at(self.world, 5, 5)
        ok, _, state = self.world.fire(5, 5)
        self.assertTrue(ok)
        self.assertEqual(state["mode"], "paused")
        self.assertEqual(state["target"], "F1")
        self.assertTrue(state["path"])
        self.world.start()
        self.assertEqual(self.world.snapshot()["mode"], "running")

    def test_removing_last_pending_fire_completes_checked_devices(self):
        for device in self.world.devices:
            device["checked"] = True
        checkpoint_at(self.world, 5, 5)
        self.world.fire(5, 5)
        self.assertEqual(self.world.start()[2]["mode"], "running")
        checkpoint_at(self.world, 5, 5)
        ok, _, state = self.world.fire(5, 5)
        self.assertTrue(ok)
        self.assertEqual(state["mode"], "running")
        self.assertEqual(state["target"], "T0")
        self.assertTrue(state["path"])
        while self.world.mode == "running":
            self.world.step()
        self.assertEqual(self.world.mode, "complete")
        self.assertEqual(self.world.robot, [1, 1])

    def test_idle_and_paused_keep_mode_with_new_fire(self):
        idle = World()
        checkpoint_at(idle, 5, 5)
        idle.fire(5, 5)
        state = idle.snapshot()
        self.assertEqual(state["mode"], "idle")
        self.assertEqual(state["target"], "F1")
        self.assertTrue(state["path"])

        paused = World()
        paused.mode = "paused"
        checkpoint_at(paused, 5, 5)
        paused.fire(5, 5)
        state = paused.snapshot()
        self.assertEqual(state["mode"], "paused")
        self.assertEqual(state["target"], "F1")

    def test_running_with_unreachable_fire_continues_reachable_device(self):
        self.world.start()
        self.world.devices[3].update(x=10, y=10)
        self.world.fire(10, 10)
        self.world.obstacles = [[10, 9], [11, 10], [10, 11], [9, 10]]
        state = self.world.step()[2]
        self.assertEqual(state["mode"], "running")
        self.assertEqual(state["target"], "D1")
        self.assertTrue(state["path"])
        self.assertFalse(state["fires"][0]["observed"])
        self.assertIn({"kind": "fire", "id": "F1"}, state["navigation"]["blocked"])

    def test_reset_clears_fires_ids_events_and_logs(self):
        self.world.robot = [5, 6]
        checkpoint_at(self.world, 5, 5)
        self.world.fire(5, 5)
        self.world.start()
        self.world.step()
        self.assertEqual(len(self.world.snapshot()["events"]), 1)

        ok, _, state = self.world.reset()
        self.assertTrue(ok)
        self.assertEqual(state["scene_id"], 2)
        self.assertEqual(state["fires"], [])
        self.assertEqual(state["logs"], [])
        self.assertEqual(state["events"], [])

        self.world.robot = [5, 6]
        checkpoint_at(self.world, 5, 5)
        self.world.fire(5, 5)
        self.assertEqual(self.world.snapshot()["fires"][0]["id"], "F1")
        self.world.start()
        self.world.step()
        events = self.world.snapshot()["events"]
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["id"], 1)
        self.assertEqual(events[0]["fire_id"], "F1")

    def test_concurrent_edit_and_step_keep_snapshots_consistent(self):
        self.world.start()
        results = []
        failures = []

        def editor(x, y):
            try:
                results.append(self.world.fire(x, y)[2])
            except Exception as error:  # noqa: BLE001
                failures.append(error)

        def stepper():
            try:
                results.append(self.world.step()[2])
            except Exception as error:  # noqa: BLE001
                failures.append(error)

        checkpoint_at(self.world, 4, 4)
        checkpoint_at(self.world, 4, 5)
        threads = [threading.Thread(target=editor, args=(4, 4)),
                   threading.Thread(target=editor, args=(4, 5)),
                   threading.Thread(target=stepper),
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
            fire_ids = [fire["id"] for fire in state["fires"]]
            self.assertEqual(len(fire_ids), len(set(fire_ids)))
            for fire in state["fires"]:
                self.assertNotIn((fire["x"], fire["y"]), WALL_SET)
                self.assertNotIn((fire["x"], fire["y"]), DEVICE_CELLS)


class FireHttpTests(unittest.TestCase):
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

    def test_fire_add_and_remove_wrapper(self):
        status, headers, body = self.post_json("/api/fire", {"x": 3, "y": 2})
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Content-Type"), "application/json; charset=utf-8")
        self.assertEqual(headers.get("Cache-Control"), "no-store")
        self.assertEqual(int(headers.get("Content-Length")), len(body))
        payload = json.loads(body)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["state"]["fires"],
                         [{"id": "F1", "x": 3, "y": 2, "observed": False}])

        status, _, body = self.post_json("/api/fire", {"x": 3, "y": 2})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["state"]["fires"], [])

    def test_fire_rejects_invalid_payloads_without_change(self):
        cases = ({}, {"x": 5}, {"y": 4}, {"x": 3, "y": 2, "z": 1},
                 {"x": True, "y": 4}, {"x": 5.0, "y": 4}, {"x": "5", "y": 4},
                 {"x": -1, "y": 4}, {"x": 18, "y": 4}, {"x": 5, "y": 12},
                 {"x": 6, "y": 2}, {"x": 1, "y": 1}, {"x": 5, "y": 4})
        for payload in cases:
            status, _, body = self.post_json("/api/fire", payload)
            self.assertEqual(status, 400, payload)
            self.assertEqual(json.loads(body)["ok"], False)
        self.assertEqual(self.world.snapshot()["fires"], [])
        self.assertEqual(self.world.snapshot()["logs"], [])

    def test_random_fire_success_and_rejects_parameters(self):
        status, _, body = self.post_json("/api/random-fire", {})
        self.assertEqual(status, 200)
        payload = json.loads(body)
        self.assertEqual(len(payload["state"]["fires"]), 1)
        fire = payload["state"]["fires"][0]
        self.assertIn((fire["x"], fire["y"]), candidate_cells(World()))

        status, _, body = self.post_json("/api/random-fire", {"x": 1})
        self.assertEqual(status, 400)
        self.assertEqual(json.loads(body)["ok"], False)

    def test_random_fire_without_candidates_returns_400(self):
        for x, y in sorted(DEVICE_CELLS):
            self.assertTrue(self.world.fire(x, y)[0])
        before = self.world.snapshot()
        status, _, body = self.post_json("/api/random-fire", {})
        self.assertEqual(status, 400)
        self.assertEqual(json.loads(body)["ok"], False)
        self.assertEqual(self.world.snapshot(), before)

    def test_wrong_methods_and_head(self):
        status, headers, body = self.request("/api/fire")
        self.assertEqual(status, 405)
        self.assertIn("application/json", headers.get("Content-Type"))
        self.assertEqual(json.loads(body)["ok"], False)

        status, headers, body = self.request("/api/fire", "HEAD")
        self.assertEqual(status, 405)
        self.assertEqual(body, b"")
        self.assertIn("application/json", headers.get("Content-Type"))

    def test_body_limits_and_truncation(self):
        status, _, body = self.request("/api/fire", "POST", b"x" * 65537,
                                       "application/json")
        self.assertEqual(status, 413)
        self.assertEqual(json.loads(body)["ok"], False)
        self.assertEqual(self.world.snapshot()["fires"], [])

        padded = b'{"x":3,"y":2}' + b" " * (65536 - len('{"x":3,"y":2}'))
        status, _, body = self.request("/api/fire", "POST", padded,
                                       "application/json")
        self.assertEqual(status, 200, body)
        self.assertEqual(json.loads(body)["state"]["fires"][0]["id"], "F1")

        fresh = World()
        httpd = create_server("127.0.0.1", 0, fresh)
        port = httpd.server_address[1]
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=10) as sock:
                sock.sendall(
                    b"POST /api/fire HTTP/1.1\r\nHost: h\r\n"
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
            self.assertEqual(fresh.snapshot()["fires"], [])
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=10)

    def test_running_edit_replans_over_http(self):
        self.world.robot = [3, 1]
        self.post_json("/api/start", {})
        status, _, body = self.post_json("/api/fire", {"x": 3, "y": 2})
        self.assertEqual(status, 200)
        state = json.loads(body)["state"]
        self.assertEqual(state["mode"], "running")
        self.assertEqual(state["target"], "F1")
        self.assertEqual(state["path"], [[3, 1]])

        status, _, body = self.post_json("/api/step", {})
        self.assertEqual(status, 200)
        state = json.loads(body)["state"]
        self.assertTrue(state["fires"][0]["observed"])
        self.assertEqual(state["events"][0]["category"], "fire")
        self.assertEqual(state["steps"], 0)

    def test_keep_alive_after_fire_edit(self):
        import http.client

        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.request("POST", "/api/fire", body=b'{"x":3,"y":2}',
                         headers={**guard_headers(self.httpd), "Content-Type": "application/json"})
            first = conn.getresponse()
            self.assertEqual(first.status, 200)
            self.assertTrue(json.loads(first.read())["ok"])

            conn.request("GET", "/api/state")
            second = conn.getresponse()
            self.assertEqual(second.status, 200)
            self.assertEqual(len(json.loads(second.read())["fires"]), 1)
        finally:
            conn.close()

    def test_unknown_future_path_still_404(self):
        # D10 已实现案件接口；真正未知路径必须 404。
        status, _, body = self.post_json("/api/unknown", {})
        self.assertEqual(status, 404)
        self.assertEqual(json.loads(body)["ok"], False)


if __name__ == "__main__":
    unittest.main()
