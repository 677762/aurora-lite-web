"""Keep completed-round facts distinct from cumulative/current state."""
import copy
import http.client
import json
import threading
import unittest

import ai_assistant as ai
import ai_server
import server


class RoundScopeTests(unittest.TestCase):
    def completed_world(self, count=2):
        world = server.World()
        self.assertTrue(world.configure_patrol('cycle', 3, 'off', 0, 0)[0])
        self.assertTrue(world.start()[0])
        for round_id in range(1, count + 1):
            for _ in range(500):
                if world.snapshot()['mode'] == 'complete':
                    break
                self.assertTrue(world.step()[0])
            else:
                self.fail('isolated patrol did not finish')
            if round_id < count:
                state = world.snapshot()
                self.assertTrue(world.next_round(state['scene_id'], round_id)[0])
                self.assertTrue(world.depart(state['scene_id'], round_id + 1)[0])
        return world

    def assert_latest_round(self, answer, round_id, steps):
        self.assertRegex(answer, rf'最近已完成第 {round_id} 轮：移动 {steps} 步')

    def test_status_separates_last_completed_round_from_cumulative_steps(self):
        world = self.completed_world()
        state = world.snapshot()
        self.assertEqual(state['steps'], 96)
        answer = ai.render_answer('status', state)
        self.assertIn('累计移动 96 步', answer)
        self.assert_latest_round(answer, 2, 48)
        self.assertNotIn('最近已完成第 2 轮：移动 96 步', answer)
        self.assertEqual(state, world.snapshot())

    def test_active_round_keeps_the_previous_completed_round(self):
        world = self.completed_world()
        state = world.snapshot()
        self.assertTrue(world.next_round(state['scene_id'], 2)[0])
        self.assertTrue(world.depart(state['scene_id'], 3)[0])
        self.assertTrue(world.step()[0])
        state = world.snapshot()
        answer = ai.render_answer('status', state)
        self.assertIn('第 3 轮', answer)
        self.assert_latest_round(answer, 2, 48)
        self.assertNotIn('最近已完成第 3 轮', answer)
        self.assertEqual(state, world.snapshot())

    def test_latest_record_is_not_first_record_or_total(self):
        state = self.completed_world().snapshot()
        state['steps'] = 42
        state['patrol']['history'][0]['steps'] = 13
        state['patrol']['history'][1]['steps'] = 29
        before = copy.deepcopy(state)
        for intent in ('status', 'report'):
            with self.subTest(intent=intent):
                answer = ai.render_answer(intent, state)
                self.assertIn('累计移动 42 步', answer)
                self.assert_latest_round(answer, 2, 29)
                self.assertNotIn('最近已完成第 2 轮：移动 42 步', answer)
        self.assertEqual(state, before)

    def test_missing_or_reset_history_is_explicit(self):
        finished = self.completed_world()
        self.assertTrue(finished.reset()[0])
        for state in (server.World().snapshot(), finished.snapshot()):
            for intent in ('status', 'report'):
                with self.subTest(scene=state['scene_id'], intent=intent):
                    answer = ai.render_answer(intent, state)
                    self.assertIn('尚无已完成轮次', answer)
                    self.assertNotIn('最近已完成第', answer)

    def test_http_status_classification_still_returns_completed_round_facts(self):
        world = self.completed_world()
        before = world.snapshot()
        httpd = ai_server.create_server(port=0, world=world, classifier=lambda _: 'status')
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        conn = http.client.HTTPConnection('127.0.0.1', httpd.server_port, timeout=5)
        self.addCleanup(conn.close)
        body = json.dumps({'question': '刚完成那轮走了多少步？'}, ensure_ascii=False).encode()
        conn.request('POST', '/api/assistant', body, {'Content-Type': 'application/json', 'X-Aurora-AI': 'readonly-v1'})
        response = conn.getresponse()
        result = json.loads(response.read())
        self.assertEqual(response.status, 200)
        self.assertEqual(result['intent'], 'status')
        self.assert_latest_round(result['answer'], 2, 48)
        self.assertIn('累计移动 96 步', result['answer'])
        self.assertEqual(before, world.snapshot())


if __name__ == '__main__':
    unittest.main()
