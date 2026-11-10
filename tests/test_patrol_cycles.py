"""Fixed order, real return journey, and independently recorded patrol rounds."""
import concurrent.futures
import http.client
import json
from control_test_client import guard_headers
import threading
import unittest
from unittest.mock import patch

from server import World, START, create_server


CONFIG = dict(mode="cycle", rounds=3, fire_rule="per_round",
              fire_probability=25, rest_seconds=10)


class PatrolCycles(unittest.TestCase):
    def test_checkpoint_numbers_follow_the_perimeter_loop(self):
        self.assertEqual([(d['id'], d['x'], d['y']) for d in World().devices],
                         [('D1', 3, 2), ('D2', 3, 9), ('D3', 14, 9), ('D4', 14, 2)])

    def setUp(self):
        self.random = patch("server.random.random", return_value=1.0).start()
        self.addCleanup(patch.stopall)
        self.w = World()

    def configure(self, **changes):
        result = self.w.configure_patrol(**(CONFIG | changes))
        self.assertTrue(result[0], result[1])

    def finish(self):
        order = []
        for _ in range(500):
            before = self.w.snapshot()
            if before["mode"] != "running":
                break
            ok, message, state = self.w.step()
            self.assertTrue(ok, message)
            order.extend(d["id"] for d, old in zip(state["devices"], before["devices"])
                         if d["checked"] and not old["checked"])
            self.assertLessEqual(state["steps"] - before["steps"], 1)
            self.assertEqual(sum(abs(a-b) for a, b in zip(before["robot"], state["robot"])),
                             state["steps"] - before["steps"])
            for case in state["incidents"]:
                if case["status"] == "photo_pending":
                    self.assertTrue(self.w.photo_complete(state["scene_id"], case["photo_event_id"])[0])
        else:
            self.fail("patrol did not terminate")
        return order, self.w.snapshot()

    def test_default_five_rounds_reroll_rest_and_stop_then_reset(self):
        expected = dict(mode="cycle", rounds=5, fire_rule="per_round",
                        fire_probability=25, rest_seconds=6)
        self.assertEqual(self.w.snapshot()["patrol"]["config"], expected)
        self.random.return_value = 0.0
        with patch("server.time.time", return_value=1000.0) as clock:
            self.w.start()
            for round_id in range(1, 6):
                order, state = self.finish()
                self.assertEqual(order, ["D1", "D2", "D3", "D4"])
                self.assertEqual(state["robot"], list(START))
                self.assertEqual(len(state["events"]), round_id * 4)
                self.assertEqual(len(state["patrol"]["history"]), round_id)
                self.assertEqual(self.random.call_count, round_id * 4)
                if round_id < 5:
                    self.assertTrue(self.w.next_round(state["scene_id"], round_id)[0])
                    resting = self.w.depart(state["scene_id"], round_id + 1)[2]
                    self.assertEqual(resting["mode"], "paused")
                    self.assertEqual(resting["steps"], state["steps"])
                    clock.return_value += 6
                    self.assertEqual(self.w.depart(state["scene_id"], round_id + 1)[2]["mode"], "running")
            self.assertFalse(state["patrol"]["auto_requested"])
            self.assertFalse(self.w.next_round(state["scene_id"], 5)[0])
        reset = self.w.reset()[2]
        self.assertEqual(reset["patrol"]["config"], expected)
        self.assertEqual(reset["steps"], 0)
        self.assertEqual(reset["events"], [])

    def test_fixed_order_and_return_are_real_moves(self):
        self.w.start()
        order, state = self.finish()
        self.assertEqual(order, ["D1", "D2", "D3", "D4"])
        self.assertEqual(state["robot"], list(START))
        self.assertEqual(state["steps"], 48)
        self.assertEqual(len(state["trail"]), 49)

    def test_fire_at_d4_does_not_preempt_d1(self):
        self.w.fire(14, 9)
        self.w.start()
        self.assertEqual(self.w.target, "D1")
        order, state = self.finish()
        self.assertEqual(order, ["D1", "D2", "D3", "D4"])
        self.assertEqual(state["incidents"][0]["status"], "photographed")
        self.assertEqual(state["robot"], list(START))

    def test_blocked_current_checkpoint_waits_even_if_others_reachable(self):
        self.w.obstacles = [[2, 2], [3, 1], [4, 2], [3, 3]]
        self.w.start()
        state = self.w.snapshot()
        self.assertEqual(state["mode"], "paused")
        self.assertEqual(state["target"], "D1")
        self.assertTrue(state["navigation"]["waiting"])
        self.w.obstacle(2, 2)
        self.assertEqual(self.w.mode, "running")
        self.assertEqual(self.w.target, "D1")

    def test_blocked_return_cannot_complete_or_advance(self):
        self.configure()
        self.w.start()
        while not all(d["checked"] for d in self.w.devices):
            self.w.step()
        self.assertEqual(self.w.target_kind, "home")
        for x, y in [(1, 0), (2, 1), (1, 2), (0, 1)]:
            self.w.obstacle(x, y)
        self.assertTrue(self.w.snapshot()["navigation"]["waiting"])
        self.assertEqual(self.w.snapshot()["patrol"]["history"], [])
        self.assertFalse(self.w.next_round(1, 1)[0])
        self.w.obstacle(2, 1)
        self.assertEqual(self.w.mode, "running")
        self.finish()
        self.assertEqual(self.w.robot, list(START))

    def test_three_rounds_keep_position_counts_history_and_unique_events(self):
        self.configure(fire_probability=100)
        self.random.return_value = 0.0
        self.w.start()
        for round_id in range(1, 4):
            order, state = self.finish()
            self.assertEqual(order, ["D1", "D2", "D3", "D4"])
            self.assertEqual(state["robot"], list(START))
            self.assertEqual(len(state["patrol"]["history"]), round_id)
            self.assertEqual(len(state["events"]), 4 * round_id)
            self.assertTrue(all(c["status"] == "photographed" for c in state["incidents"]))
            if round_id < 3:
                with patch("server.time.time", return_value=1000):
                    ok, _, rest = self.w.next_round(1, round_id)
                    self.assertTrue(ok)
                    self.assertEqual(rest["robot"], list(START))
                    self.assertEqual(rest["steps"], state["steps"])
                    self.assertEqual(rest["patrol"]["phase"], "resting")
                    self.assertEqual(rest["patrol"]["depart_at"], 1010000)
                    self.assertEqual(len(rest["fires"]), 4)
                    self.assertEqual(self.w.start()[2]["patrol"]["phase"], "resting")
                with patch("server.time.time", return_value=1010):
                    self.w.start()
                self.assertEqual(self.w.mode, "running")
        before = self.w.snapshot()
        self.assertFalse(self.w.next_round(1, 3)[0])
        self.assertEqual(before, self.w.snapshot())
        self.assertEqual(self.random.call_count, 12)
        self.assertEqual([e["id"] for e in before["events"]], list(range(1, 13)))

    def test_pause_during_rest_cancels_auto_departure_without_reroll(self):
        self.configure()
        self.w.start(); self.finish()
        self.w.next_round(1, 1)
        before = self.w.snapshot()
        self.w.pause()
        self.assertFalse(self.w.snapshot()["patrol"]["auto_requested"])
        with patch("server.time.time", return_value=before["patrol"]["depart_at"] / 1000 + 1):
            self.w.start()
        self.assertEqual(self.random.call_count, 8)
        self.assertEqual(self.w.snapshot()["patrol"]["round_id"], 2)

    def test_next_is_idempotent_concurrent_and_checks_scene_and_round(self):
        self.configure(rest_seconds=0)
        self.w.start(); self.finish()
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda _: self.w.next_round(1, 1), range(8)))
        self.assertTrue(all(r[0] for r in results))
        self.assertEqual(self.w.snapshot()["patrol"]["round_id"], 2)
        self.assertEqual(self.random.call_count, 8)
        for args in [(2, 2), (1, 3), (True, 1), (1, 0), (1, "2")]:
            before = self.w.snapshot()
            self.assertFalse(self.w.next_round(*args)[0])
            self.assertEqual(before, self.w.snapshot())

    def test_automatic_departure_cannot_override_other_page_pause_or_reset(self):
        self.configure(rest_seconds=0)
        self.w.start(); self.finish(); self.w.next_round(1, 1)
        self.w.pause()
        before = self.w.snapshot()
        self.assertFalse(self.w.depart(1, 2)[0])
        self.assertEqual(self.w.snapshot(), before)
        self.w.reset()
        before = self.w.snapshot()
        self.assertFalse(self.w.depart(1, 2)[0])
        self.assertEqual(self.w.snapshot(), before)

    def test_guarded_departure_waits_deadline_and_only_one_caller_can_depart(self):
        self.configure()
        self.w.start(); self.finish()
        with patch('server.time.time', return_value=1000):
            self.w.next_round(1, 1)
            before = self.w.snapshot()
            self.assertTrue(self.w.depart(1, 2)[0])
            self.assertEqual(self.w.snapshot(), before)
        with patch('server.time.time', return_value=1010):
            with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
                results = list(pool.map(lambda _: self.w.depart(1, 2), range(4)))
        self.assertEqual(sum(r[0] for r in results), 1)
        self.assertEqual(self.w.mode, 'running')
        self.assertEqual(self.w.steps, 48)
        self.assertEqual(self.random.call_count, 8)

    def test_next_rejects_pending_photos_and_explicit_pause(self):
        self.configure()
        self.w.fire(3, 2); self.w.start()
        while self.w.mode == "running":
            self.w.step()
        self.assertFalse(self.w.next_round(1, 1)[0])
        case = self.w.incidents[0]
        self.w.photo_complete(1, case["photo_event_id"])
        self.w.pause()
        self.assertFalse(self.w.next_round(1, 1)[0])
        self.w.start()
        self.assertTrue(self.w.next_round(1, 1)[0])

    def test_manual_fire_at_visited_checkpoint_is_deferred_without_reordering(self):
        self.configure(rest_seconds=0)
        self.w.start()
        while not self.w.devices[0]["checked"]:
            self.w.step()
        self.w.step()  # leave D1 before adding fire
        self.w.fire(3, 2)
        self.assertEqual(self.w.target, "D2")
        self.assertEqual(self.w.snapshot()["patrol"]["deferred_fire_ids"], ["F1"])
        self.finish()
        self.assertFalse(self.w.fires[0]["observed"])
        self.w.next_round(1, 1); self.w.start()
        self.assertEqual(self.w.target, "F1")
        self.assertEqual(self.w.target_kind, "fire")

    def test_config_validation_is_atomic_and_locks_after_start(self):
        for key, values in {"mode": ["x", None], "rounds": [0, 21, True, 1.5],
                            "fire_probability": [-1, 101, True, "25"],
                            "rest_seconds": [-1, 61, False], "fire_rule": ["x"]}.items():
            for value in values:
                before = self.w.snapshot()
                self.assertFalse(self.w.configure_patrol(**(CONFIG | {key: value}))[0])
                self.assertEqual(before, self.w.snapshot())
        self.assertFalse(self.w.configure_patrol(**(CONFIG | {"mode": "single"}))[0])
        self.configure(); self.w.start()
        before = self.w.snapshot()
        self.assertFalse(self.w.configure_patrol(**CONFIG)[0])
        self.assertEqual(before, self.w.snapshot())

    def test_event_rules_separate_first_start_each_round_and_off(self):
        for rule, expected in [("off", 0), ("first_start", 4), ("per_round", 8)]:
            self.w = World(); self.random.reset_mock()
            self.configure(fire_rule=rule, rest_seconds=0)
            self.w.start(); self.w.pause(); self.w.start(); self.finish()
            self.w.next_round(1, 1); self.w.start()
            self.assertEqual(self.random.call_count, expected)

    def test_reset_and_deep_copy_preserve_prior_invariants(self):
        lock = self.w._lock
        self.configure(); self.w.start(); self.finish()
        snapshot = self.w.snapshot()
        snapshot["patrol"]["history"][0]["devices"][0]["checked"] = False
        self.assertTrue(self.w.snapshot()["patrol"]["history"][0]["devices"][0]["checked"])
        self.w.reset()
        self.assertIs(self.w._lock, lock)
        self.assertEqual(self.w.scene_id, 2)
        self.assertEqual(self.w.snapshot()["patrol"]["history"], [])
        self.assertEqual(self.w.snapshot()["patrol"]["round_id"], 0)
        self.assertEqual(self.w.snapshot()["patrol"]["config"]["rest_seconds"], 6)


class PatrolHTTP(unittest.TestCase):
    def setUp(self):
        self.world = World()
        self.server = create_server(port=0, world=self.world)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.conn = http.client.HTTPConnection(*self.server.server_address, timeout=3)
        self.addCleanup(self.conn.close)

    def request(self, path, body, method="POST"):
        self.conn.request(method, path, json.dumps(body),
                          guard_headers(self.server) if method == "POST" else {})
        result = self.conn.getresponse()
        raw = result.read()
        return result.status, json.loads(raw) if raw else None

    def test_config_and_next_http_validation_keep_alive_and_methods(self):
        self.assertEqual(self.request("/api/patrol/config", CONFIG)[0], 200)
        before = self.world.snapshot()
        for path, body in [("/api/patrol/config", {}), ("/api/patrol/config", CONFIG | {"extra": 1}),
                           ("/api/patrol/next", {}),
                           ("/api/patrol/config", CONFIG | {"rounds": True})]:
            self.assertEqual(self.request(path, body)[0], 400)
            self.assertEqual(before, self.world.snapshot())
        # Structurally valid driver commands require an owner before business validation.
        self.assertEqual(self.request("/api/patrol/next", {"scene_id":1,"round_id":1})[0], 409)
        self.assertEqual(self.request("/api/patrol/depart", {"scene_id":True,"round_id":2})[0], 409)
        self.assertEqual(before, self.world.snapshot())
        for path in ["/api/patrol/config", "/api/patrol/next", "/api/patrol/depart"]:
            self.assertEqual(self.request(path, {}, "HEAD"), (405, None))
            self.assertEqual(self.request(path, {}, "BREW")[0], 405)
        for payload in [{}, {"scene_id":1,"round_id":2,"extra":0}]:
            self.assertEqual(self.request('/api/patrol/depart', payload)[0], 400)
            self.assertEqual(before, self.world.snapshot())
