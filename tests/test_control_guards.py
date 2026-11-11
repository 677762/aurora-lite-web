"""Real HTTP regressions for stale commands and single-page control."""
import concurrent.futures
import http.client
import json
import threading
import unittest
from unittest.mock import patch

from server import create_server


def headers_for(state, client="tab-a"):
    control = state["control"]
    return {"X-Aurora-Instance": control["instance_id"],
            "X-Aurora-Scene": str(state["scene_id"]),
            "X-Aurora-Revision": str(control["revision"]),
            "X-Aurora-Client": client}


class ControlGuardTests(unittest.TestCase):
    def setUp(self):
        self.server = create_server(port=0)
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.random = patch("server.random.random", return_value=1)
        self.random.start()
        self.addCleanup(self.random.stop)

    def http(self, path="/api/state", body=None, headers=None):
        connection = http.client.HTTPConnection(*self.server.server_address, timeout=3)
        try:
            connection.request("GET" if body is None else "POST", path,
                               None if body is None else json.dumps(body), headers or {})
            response = connection.getresponse()
            return response.status, json.loads(response.read())
        finally:
            connection.close()

    def state(self):
        code, state = self.http()
        self.assertEqual(code, 200)
        return state

    def command(self, path, state, client="tab-a", body=None):
        return self.http(path, {} if body is None else body, headers_for(state, client))

    def test_missing_guards_reject_legacy_writes_without_changing_world(self):
        before = self.state()
        for path, body in [("/api/start", {}), ("/api/pause", {}), ("/api/step", {}),
                           ("/api/reset", {}), ("/api/move", {"direction":"right"}),
                           ("/api/fire", {"x":3,"y":2}), ("/api/random-fire", {}),
                           ("/api/obstacle", {"x":2,"y":2}), ("/api/fault", {"device_id":"D1"}),
                           ("/api/photo/complete", {"scene_id":1,"event_id":1}),
                           ("/api/fire/ack", {"scene_id":1,"fire_id":"F1"}),
                           ("/api/patrol/config", before["patrol"]["config"]),
                           ("/api/patrol/next", {"scene_id":1,"round_id":1}),
                           ("/api/patrol/depart", {"scene_id":1,"round_id":1})]:
            with self.subTest(path=path):
                self.assertEqual(self.http(path, body)[0], 428)
                self.assertEqual(self.state(), before)

    def test_reset_and_new_start_reject_old_scene_step_before_movement(self):
        code, started = self.command("/api/start", self.state())
        self.assertEqual(code, 200)
        stale = started["state"]
        code, reset = self.command("/api/reset", stale, "tab-b")
        self.assertEqual(code, 200)
        code, new = self.command("/api/start", reset["state"], "tab-b")
        self.assertEqual(code, 200)
        self.assertEqual(self.command("/api/step", stale)[0], 409)
        self.assertEqual(self.state(), new["state"])
        self.assertEqual(self.state()["steps"], 0)

    def test_other_page_cannot_start_step_or_edit_until_explicit_pause(self):
        _, started = self.command("/api/start", self.state())
        state = started["state"]
        self.assertEqual(state["control"]["owner_id"], "tab-a")
        for path, body in [("/api/start", {}), ("/api/step", {}),
                           ("/api/obstacle", {"x":2,"y":2})]:
            self.assertEqual(self.command(path, state, "tab-b", body)[0], 409)
            self.assertEqual(self.state(), state)
        code, paused = self.command("/api/pause", state, "tab-b")
        self.assertEqual(code, 200)
        self.assertIsNone(paused["state"]["control"]["owner_id"])
        self.assertEqual(self.command("/api/step", state)[0], 409)
        code, claimed = self.command("/api/start", paused["state"], "tab-b")
        self.assertEqual(code, 200)
        self.assertEqual(claimed["state"]["control"]["owner_id"], "tab-b")

    def test_same_version_concurrent_starts_have_exactly_one_winner(self):
        state = self.state()
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(self.command, "/api/start", state, client)
                       for client in ("tab-a", "tab-b")]
            results = [f.result() for f in futures]
        self.assertEqual(sorted(code for code, _ in results), [200, 409])
        self.assertEqual(self.state()["control"]["revision"], 1)

    def test_duplicate_same_version_command_cannot_move_twice(self):
        state = self.state()
        self.assertEqual(self.command("/api/move", state, body={"direction":"right"})[0], 200)
        before = self.state()
        self.assertEqual(self.command("/api/move", state, body={"direction":"right"})[0], 409)
        self.assertEqual(self.state(), before)
        self.assertEqual(before["steps"], 1)

    def test_instance_mismatch_cannot_write_even_when_scene_and_revision_match(self):
        state = self.state()
        headers = headers_for(state)
        headers["X-Aurora-Instance"] = "previous-server-instance"
        self.assertEqual(self.http("/api/reset", {}, headers)[0], 409)
        self.assertEqual(self.state(), state)
        other = create_server(port=0)
        try:
            self.assertNotEqual(other.instance_id, state["control"]["instance_id"])
        finally:
            other.server_close()

    def test_failed_business_validation_does_not_consume_revision_or_control(self):
        state = self.state()
        self.assertEqual(self.command("/api/move", state, body={"direction":"bogus"})[0], 400)
        self.assertEqual(self.state(), state)
        self.assertEqual(self.command("/api/start", state)[0], 200)

    def test_read_only_snapshots_do_not_claim_control_or_advance_revision(self):
        state = self.state()
        self.assertEqual(state["control"]["revision"], 0)
        self.assertIsNone(state["control"]["owner_id"])
        self.assertEqual(self.state(), state)
