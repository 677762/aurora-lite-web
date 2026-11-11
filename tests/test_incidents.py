"""D10 验收测试：火情案件、照片完成与人工确认。

覆盖合同第 9 节与 D10 任务单：
- alerted → photo_pending → photographed → acknowledged → cleared 全链与提前清除。
- 幂等重试、旧场景/未知/设备事件/已清除拒绝、同格新火情隔离。
- 上报/确认不改变机器人、步数、轨迹、禁行、路径、metrics 或原事件。
- reset 清空案件并复用编号；并发与真实 HTTP 严格校验。
"""

import json
from control_test_client import guard_headers, business_state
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



def create_observed_fire(world, x=3, y=2, robot=None):
    """在 robot 的相邻格放火并自动观察，返回观察后的快照。"""
    world.robot = list(robot if robot is not None else [x, y - 1])
    assert world.fire(x, y)[0]
    assert world.start()[0]
    state = world.step()[2]
    assert state["fires"][0]["observed"]
    return state


def incident_of(state, fire_id="F1"):
    return next(item for item in state["incidents"] if item["fire_id"] == fire_id)


def stable_state(state):
    """去掉允许变化的 incidents 与 logs，用于验证其余状态不变。"""
    copy = dict(state)
    copy.pop("incidents")
    copy.pop("logs")
    return copy


class IncidentCreationTests(unittest.TestCase):
    def setUp(self):
        self.world = World()

    def test_initial_incidents_empty(self):
        state = self.world.snapshot()
        self.assertEqual(state["incidents"], [])

    def test_manual_fire_creates_alerted_incident(self):
        ok, _, state = self.world.fire(3, 2)
        self.assertTrue(ok)
        self.assertEqual(state["incidents"], [{
            "id": "F1",
            "fire_id": "F1",
            "x": 3,
            "y": 2,
            "status": "alerted",
            "photo_event_id": None,
        }])
        self.assertFalse(state["fires"][0]["observed"])
        self.assertEqual(state["events"], [])

    def test_random_fire_creates_incident(self):
        class FirstChoice:
            def choice(self, sequence):
                return list(sequence)[0]

        ok, _, state = self.world.random_fire(rng=FirstChoice())
        self.assertTrue(ok)
        fire = state["fires"][0]
        self.assertEqual(len(state["incidents"]), 1)
        self.assertEqual(state["incidents"][0], {
            "id": fire["id"],
            "fire_id": fire["id"],
            "x": fire["x"],
            "y": fire["y"],
            "status": "alerted",
            "photo_event_id": None,
        })

    def test_creation_order_and_ids(self):
        self.world.fire(3, 2)
        self.world.fire(14, 9)
        incidents = self.world.snapshot()["incidents"]
        self.assertEqual([item["id"] for item in incidents], ["F1", "F2"])
        self.assertEqual([item["status"] for item in incidents], ["alerted", "alerted"])

    def test_snapshot_incidents_are_isolated(self):
        self.world.fire(3, 2)
        first = self.world.snapshot()
        first["incidents"][0]["status"] = "acknowledged"
        first["incidents"].append({"id": "F9"})
        second = self.world.snapshot()
        self.assertEqual(second["incidents"], [{
            "id": "F1", "fire_id": "F1", "x": 3, "y": 2,
            "status": "alerted", "photo_event_id": None,
        }])


class IncidentObservationTests(unittest.TestCase):
    def test_observation_binds_single_event(self):
        world = World()
        state = create_observed_fire(world)
        incident = incident_of(state)
        self.assertEqual(incident["status"], "photo_pending")
        self.assertEqual(len(state["events"]), 1)
        event = state["events"][0]
        self.assertEqual(event["category"], "fire")
        self.assertEqual(event["fire_id"], "F1")
        self.assertEqual(incident["photo_event_id"], event["id"])
        self.assertEqual(state["metrics"]["fire_photos_requested"], 1)
        self.assertFalse(any("照片已完成" in line for line in state["logs"]))

    def test_device_event_has_no_incident(self):
        world = World()
        world.fault("D1")
        world.start()
        guard = 0
        while world.snapshot()["mode"] == "running" and guard < 200:
            world.step()
            guard += 1
        state = world.snapshot()
        self.assertEqual(state["events"][0]["category"], "device")
        self.assertEqual(state["incidents"], [])


class IncidentStateMachineTests(unittest.TestCase):
    def setUp(self):
        self.world = World()

    def observed(self):
        return create_observed_fire(self.world)

    def test_full_chain_and_idempotent_retries(self):
        state = self.observed()
        event_id = state["events"][0]["id"]
        incident = incident_of(state)
        base = stable_state(state)

        ok, _, state = self.world.photo_complete(1, event_id)
        self.assertTrue(ok)
        self.assertEqual(incident_of(state)["status"], "photographed")
        self.assertEqual(stable_state(state), base)
        self.assertEqual(sum("照片已完成" in line for line in state["logs"]), 1)
        first_photo = state

        ok, _, retry = self.world.photo_complete(1, event_id)
        self.assertTrue(ok)
        self.assertEqual(retry, first_photo)

        ok, _, state = self.world.fire_ack(1, "F1")
        self.assertTrue(ok)
        self.assertEqual(incident_of(state)["status"], "acknowledged")
        self.assertEqual(sum("人工确认" in line for line in state["logs"]), 1)
        self.assertEqual(stable_state(state), base)
        acked = state

        ok, _, retry = self.world.fire_ack(1, "F1")
        self.assertTrue(ok)
        self.assertEqual(retry, acked)

        ok, _, retry = self.world.photo_complete(1, event_id)
        self.assertTrue(ok)
        self.assertEqual(retry, acked)
        self.assertEqual(incident_of(retry)["status"], "acknowledged")
        self.assertEqual(retry["events"], acked["events"])

    def test_clear_from_each_state_preserves_case(self):
        cases = ("alerted", "photo_pending", "photographed", "acknowledged")
        for target in cases:
            with self.subTest(target=target):
                world = World()
                if target == "alerted":
                    world.fire(3, 2)
                    event_id = None
                else:
                    state = create_observed_fire(world)
                    event_id = state["events"][0]["id"]
                    if target in ("photographed", "acknowledged"):
                        self.assertTrue(world.photo_complete(1, event_id)[0])
                    if target == "acknowledged":
                        self.assertTrue(world.fire_ack(1, "F1")[0])

                ok, _, state = world.fire(3, 2)
                self.assertTrue(ok)
                self.assertEqual(state["fires"], [])
                incident = incident_of(state)
                self.assertEqual(incident["status"], "cleared")
                self.assertEqual(incident["x"], 3)
                self.assertEqual(incident["y"], 2)
                self.assertEqual(incident["photo_event_id"], event_id)
                event_count = len(state["events"])

                before = world.snapshot()
                if event_id is not None:
                    self.assertFalse(world.photo_complete(1, event_id)[0])
                self.assertFalse(world.fire_ack(1, "F1")[0])
                self.assertEqual(world.snapshot(), before)
                self.assertEqual(len(world.snapshot()["events"]), event_count)

    def test_same_cell_readd_is_new_case_and_old_event_rejected(self):
        self.world.configure_patrol("cycle", 2, "off", 0, 0)
        state = self.observed()
        old_event = state["events"][0]["id"]
        self.assertEqual(self.world.fire(3, 2)[2]["fires"], [])

        ok, _, state = self.world.fire(3, 2)
        self.assertTrue(ok)
        incidents = state["incidents"]
        self.assertEqual([item["id"] for item in incidents], ["F1", "F2"])
        self.assertEqual(incidents[0]["status"], "cleared")
        self.assertEqual(incidents[1]["status"], "alerted")
        self.assertIsNone(incidents[1]["photo_event_id"])

        before = self.world.snapshot()
        self.assertFalse(self.world.photo_complete(1, old_event)[0])
        self.assertFalse(self.world.fire_ack(1, "F2")[0])
        self.assertEqual(self.world.snapshot(), before)

        self.assertTrue(self.world.start()[0])
        while self.world.mode == "running":
            self.world.step()
        self.assertTrue(self.world.next_round(1, 1)[0])
        self.world.start()
        while not self.world.fires[0]["observed"]:
            state = self.world.step()[2]
        new_event = state["events"][-1]["id"]
        self.assertEqual(new_event, old_event + 1)
        self.assertEqual(incident_of(state, "F2")["photo_event_id"], new_event)

    def test_ack_before_photo_is_rejected(self):
        self.world.fire(3, 2)
        before = self.world.snapshot()
        ok, message, state = self.world.fire_ack(1, "F1")
        self.assertFalse(ok)
        self.assertTrue(message)
        self.assertIsNone(state)
        self.assertEqual(self.world.snapshot(), before)

    def test_device_event_cannot_complete_fire_photo(self):
        self.world.fault("D1")
        self.world.start()
        guard = 0
        while not self.world.snapshot()["events"] and guard < 200:
            self.world.step()
            guard += 1
        state = self.world.snapshot()
        device_event = state["events"][0]["id"]
        self.assertEqual(state["events"][0]["category"], "device")
        before = self.world.snapshot()
        self.assertFalse(self.world.photo_complete(state["scene_id"], device_event)[0])
        self.assertEqual(self.world.snapshot(), before)

    def test_invalid_arguments_leave_state_unchanged(self):
        state = self.observed()
        event_id = state["events"][0]["id"]
        before = self.world.snapshot()
        photo_cases = [
            (True, event_id), (1.0, event_id), ("1", event_id), (None, event_id),
            (0, event_id), (-1, event_id), (2, event_id),
            (1, True), (1, 1.0), (1, "1"), (1, None), (1, 0), (1, -1),
            (1, 999),
        ]
        for scene_id, event in photo_cases:
            ok, message, result = self.world.photo_complete(scene_id, event)
            self.assertFalse(ok, (scene_id, event))
            self.assertTrue(message)
            self.assertIsNone(result)
            self.assertEqual(self.world.snapshot(), before)

        ack_cases = [
            (True, "F1"), (1.0, "F1"), ("1", "F1"), (None, "F1"),
            (0, "F1"), (-1, "F1"), (2, "F1"),
            (1, "f1"), (1, "F9"), (1, 1), (1, True), (1, None),
        ]
        for scene_id, fire_id in ack_cases:
            ok, message, result = self.world.fire_ack(scene_id, fire_id)
            self.assertFalse(ok, (scene_id, fire_id))
            self.assertTrue(message)
            self.assertIsNone(result)
            self.assertEqual(self.world.snapshot(), before)

    def test_old_scene_rejected_after_reset_even_with_reused_ids(self):
        state = self.observed()
        old_event = state["events"][0]["id"]
        self.assertTrue(self.world.reset()[0])
        self.assertEqual(self.world.snapshot()["scene_id"], 2)

        self.world.robot = [3, 1]
        self.world.fire(3, 2)
        self.world.start()
        state = self.world.step()[2]
        new_event = state["events"][0]["id"]
        self.assertEqual((new_event, incident_of(state)["id"]), (old_event, "F1"))

        before = self.world.snapshot()
        self.assertFalse(self.world.photo_complete(1, new_event)[0])
        self.assertFalse(self.world.fire_ack(1, "F1")[0])
        self.assertEqual(self.world.snapshot(), before)

        self.assertTrue(self.world.photo_complete(2, new_event)[0])
        self.assertTrue(self.world.fire_ack(2, "F1")[0])

    def test_transitions_do_not_change_movement_or_metrics(self):
        state = self.observed()
        base = stable_state(state)
        event_id = state["events"][0]["id"]
        self.world.photo_complete(1, event_id)
        self.world.fire_ack(1, "F1")
        state = self.world.snapshot()
        self.assertEqual(stable_state(state), base)
        self.assertEqual(state["metrics"], base["metrics"])
        self.assertEqual(state["events"], base["events"])
        self.assertEqual(state["robot"], base["robot"])
        self.assertEqual(state["path"], base["path"])
        self.assertFalse(self.world.is_walkable(3, 2))
        self.assertTrue(state["fires"][0]["observed"])


class IncidentResetTests(unittest.TestCase):
    def test_reset_clears_incidents_and_keeps_lock(self):
        world = World()
        lock = world._lock
        state = create_observed_fire(world)
        event_id = state["events"][0]["id"]
        world.photo_complete(1, event_id)
        world.fire_ack(1, "F1")
        self.assertEqual(len(world.snapshot()["incidents"]), 1)

        ok, _, state = world.reset()
        self.assertTrue(ok)
        self.assertIs(world._lock, lock)
        self.assertEqual(state["scene_id"], 2)
        self.assertEqual(state["incidents"], [])
        self.assertEqual(state["events"], [])

        world.fire(3, 2)
        self.assertEqual(world.snapshot()["incidents"][0]["id"], "F1")


class IncidentConcurrencyTests(unittest.TestCase):
    def test_duplicate_complete_and_ack_are_idempotent(self):
        world = World()
        state = create_observed_fire(world)
        event_id = state["events"][0]["id"]
        failures = []

        def complete():
            try:
                self.assertTrue(world.photo_complete(1, event_id)[0])
            except Exception as error:  # noqa: BLE001
                failures.append(error)

        threads = [threading.Thread(target=complete) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=20)
        self.assertFalse(failures, failures)
        state = world.snapshot()
        self.assertEqual(incident_of(state)["status"], "photographed")
        self.assertEqual(sum("照片已完成" in line for line in state["logs"]), 1)

        def ack():
            try:
                self.assertTrue(world.fire_ack(1, "F1")[0])
            except Exception as error:  # noqa: BLE001
                failures.append(error)

        threads = [threading.Thread(target=ack) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=20)
        self.assertFalse(failures, failures)
        state = world.snapshot()
        self.assertEqual(incident_of(state)["status"], "acknowledged")
        self.assertEqual(sum("人工确认" in line for line in state["logs"]), 1)

    def test_clear_while_completing_stays_consistent(self):
        world = World()
        state = create_observed_fire(world)
        event_id = state["events"][0]["id"]
        outcomes = []

        def complete():
            outcomes.append(world.photo_complete(1, event_id)[0])

        def clear():
            outcomes.append(world.fire(3, 2)[0])

        threads = [threading.Thread(target=complete), threading.Thread(target=clear)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=20)
        state = world.snapshot()
        incident = incident_of(state)
        self.assertIn(incident["status"], {"photographed", "cleared"})
        if incident["status"] == "cleared":
            self.assertFalse(world.photo_complete(1, event_id)[0])
        else:
            self.assertEqual(len(state["fires"]), 1)


class IncidentHttpTests(unittest.TestCase):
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

    def prepare_observed(self):
        self.world.robot = [3, 1]
        self.post_json("/api/fire", {"x": 3, "y": 2})
        self.post_json("/api/start", {})
        status, _, body = self.post_json("/api/step", {})
        self.assertEqual(status, 200)
        state = json.loads(body)["state"]
        return state["events"][0]["id"]

    def test_get_and_fire_post_include_incidents(self):
        status, _, body = self.request("/api/state")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["incidents"], [])

        status, _, body = self.post_json("/api/fire", {"x": 3, "y": 2})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["state"]["incidents"][0]["status"], "alerted")

    def test_full_flow_over_http(self):
        event_id = self.prepare_observed()
        payload = {"scene_id": 1, "event_id": event_id}
        status, _, body = self.post_json("/api/photo/complete", payload)
        self.assertEqual(status, 200)
        state = json.loads(body)["state"]
        self.assertEqual(state["incidents"][0]["status"], "photographed")

        status, _, body = self.post_json("/api/photo/complete", payload)
        self.assertEqual(status, 200)
        self.assertEqual(business_state(json.loads(body)["state"]), business_state(state))

        ack = {"scene_id": 1, "fire_id": "F1"}
        status, _, body = self.post_json("/api/fire/ack", ack)
        self.assertEqual(status, 200)
        state = json.loads(body)["state"]
        self.assertEqual(state["incidents"][0]["status"], "acknowledged")

        status, _, body = self.post_json("/api/fire/ack", ack)
        self.assertEqual(status, 200)
        self.assertEqual(business_state(json.loads(body)["state"]), business_state(state))

    def test_photo_complete_payload_validation(self):
        event_id = self.prepare_observed()
        before = self.world.snapshot()
        cases = ({}, {"scene_id": 1}, {"event_id": event_id},
                 {"scene_id": 1, "event_id": event_id, "x": 1},
                 {"scene_id": True, "event_id": event_id},
                 {"scene_id": 1.0, "event_id": event_id},
                 {"scene_id": "1", "event_id": event_id},
                 {"scene_id": None, "event_id": event_id},
                 {"scene_id": 0, "event_id": event_id},
                 {"scene_id": 2, "event_id": event_id},
                 {"scene_id": 1, "event_id": True},
                 {"scene_id": 1, "event_id": 999})
        for payload in cases:
            status, _, body = self.post_json("/api/photo/complete", payload)
            self.assertEqual(status, 400, payload)
            self.assertEqual(json.loads(body)["ok"], False)
        self.assertEqual(self.world.snapshot(), before)

    def test_fire_ack_payload_validation(self):
        self.world.robot = [3, 1]
        self.post_json("/api/fire", {"x": 3, "y": 2})
        self.post_json("/api/start", {})
        self.post_json("/api/step", {})
        before = self.world.snapshot()
        cases = ({}, {"scene_id": 1}, {"fire_id": "F1"},
                 {"scene_id": 1, "fire_id": "F1", "x": 1},
                 {"scene_id": True, "fire_id": "F1"},
                 {"scene_id": 0, "fire_id": "F1"},
                 {"scene_id": 2, "fire_id": "F1"},
                 {"scene_id": 1, "fire_id": "f1"},
                 {"scene_id": 1, "fire_id": "F9"},
                 {"scene_id": 1, "fire_id": 1},
                 {"scene_id": 1, "fire_id": True})
        # 未拍照时也不能确认
        for payload in cases:
            status, _, body = self.post_json("/api/fire/ack", payload)
            self.assertEqual(status, 400, payload)
            self.assertEqual(json.loads(body)["ok"], False)
        self.assertEqual(self.world.snapshot(), before)

    def test_invalid_json_utf8_empty_and_non_object(self):
        for path in ("/api/photo/complete", "/api/fire/ack"):
            for raw in (b"", b"not json", b"\xff\xfe", b"[]", b"null", b'"x"'):
                status, _, body = self.request(path, "POST", raw,
                                               "application/json")
                self.assertEqual(status, 400, (path, raw))
                self.assertEqual(json.loads(body)["ok"], False)
        self.assertEqual(self.world.snapshot()["incidents"], [])

    def test_wrong_methods_head_and_unknown_path(self):
        for path in ("/api/photo/complete", "/api/fire/ack"):
            status, headers, body = self.request(path)
            self.assertEqual(status, 405, path)
            self.assertIn("application/json", headers.get("Content-Type"))
            self.assertEqual(json.loads(body)["ok"], False)

            status, headers, body = self.request(path, "HEAD")
            self.assertEqual(status, 405)
            self.assertEqual(body, b"")

        status, _, body = self.post_json("/api/unknown", {})
        self.assertEqual(status, 404)
        self.assertEqual(json.loads(body)["ok"], False)

    def test_body_limits_and_truncated_request(self):
        event_id = self.prepare_observed()
        before = self.world.snapshot()
        status, _, body = self.request("/api/photo/complete", "POST",
                                       b"x" * 65537, "application/json")
        self.assertEqual(status, 413)
        self.assertEqual(json.loads(body)["ok"], False)
        self.assertEqual(self.world.snapshot(), before)

        raw = json.dumps({"scene_id": 1, "event_id": event_id}).encode("utf-8")
        padded = raw + b" " * (65536 - len(raw))
        status, _, body = self.request("/api/photo/complete", "POST", padded,
                                       "application/json")
        self.assertEqual(status, 200, body)
        self.assertEqual(json.loads(body)["state"]["incidents"][0]["status"],
                         "photographed")

        fresh = World()
        fresh.robot = [3, 1]
        fresh.fire(3, 2)
        fresh.start()
        fresh.step()
        httpd = create_server("127.0.0.1", 0, fresh)
        port = httpd.server_address[1]
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=10) as sock:
                sock.sendall(
                    b"POST /api/photo/complete HTTP/1.1\r\nHost: h\r\n"
                    b"Content-Type: application/json\r\nContent-Length: 10\r\n"
                    b"Connection: close\r\n\r\nxx")
                sock.shutdown(socket.SHUT_WR)
                raw_response = b""
                while True:
                    data = sock.recv(65536)
                    if not data:
                        break
                    raw_response += data
            head, _, tail = raw_response.partition(b"\r\n\r\n")
            self.assertTrue(head.startswith(b"HTTP/1.1 400"), head)
            self.assertEqual(json.loads(tail)["ok"], False)
            self.assertEqual(fresh.snapshot()["incidents"][0]["status"],
                             "photo_pending")
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=10)

    def test_keep_alive_after_photo_complete(self):
        import http.client

        event_id = self.prepare_observed()
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.request("POST", "/api/photo/complete",
                         body=json.dumps({"scene_id": 1, "event_id": event_id}).encode(),
                         headers={**guard_headers(self.httpd), "Content-Type": "application/json"})
            first = conn.getresponse()
            self.assertEqual(first.status, 200)
            self.assertEqual(json.loads(first.read())["state"]["incidents"][0]["status"],
                             "photographed")

            conn.request("GET", "/api/state")
            second = conn.getresponse()
            self.assertEqual(second.status, 200)
            self.assertEqual(json.loads(second.read())["incidents"][0]["status"],
                             "photographed")
        finally:
            conn.close()


class FullPatrolRegressionTests(unittest.TestCase):
    def test_patrol_steps_trail_and_devices_unchanged(self):
        world = World()
        world.start()
        guard = 0
        while world.snapshot()["mode"] == "running" and guard < 500:
            world.step()
            guard += 1
        state = world.snapshot()
        self.assertEqual(state["mode"], "complete")
        self.assertEqual(state["steps"], 48)
        self.assertEqual(len(state["trail"]), 49)
        self.assertEqual(sum(1 for device in state["devices"] if device["checked"]), 4)
        self.assertEqual(state["incidents"], [])


if __name__ == "__main__":
    unittest.main()
