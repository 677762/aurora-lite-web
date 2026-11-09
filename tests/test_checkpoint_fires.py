"""检查点火情与每场景首次启动概率判定；固定随机输入，验证真实 World。"""
import threading
import unittest
from unittest.mock import patch
from server import World

CELLS = [(3, 2), (14, 2), (3, 9), (14, 9)]

class CheckpointFireTests(unittest.TestCase):
    def setUp(self):
        self.random = patch('server.random.random', return_value=1.0).start()
        self.addCleanup(patch.stopall)
        self.world = World()

    def test_manual_fire_only_at_checkpoint_and_failure_is_atomic(self):
        for cell in [(5, 4), (1, 1), (6, 2), (-1, 0), (True, 2)]:
            before = self.world.snapshot()
            self.assertFalse(self.world.fire(*cell)[0])
            self.assertEqual(before, self.world.snapshot())
        for cell in CELLS:
            self.assertTrue(self.world.fire(*cell)[0])
        self.assertEqual({(f['x'], f['y']) for f in self.world.snapshot()['fires']}, set(CELLS))

    def test_random_button_selects_all_four_without_duplicates_then_rejects(self):
        for _ in range(4):
            self.assertTrue(self.world.random_fire()[0])
        before = self.world.snapshot()
        self.assertEqual({(f['x'], f['y']) for f in before['fires']}, set(CELLS))
        self.assertFalse(self.world.random_fire()[0])
        self.assertEqual(before, self.world.snapshot())
        self.world.fire(3, 2)
        self.assertTrue(self.world.random_fire()[0])
        self.assertEqual(self.world.snapshot()['fires'][-1]['id'], 'F5')

    def test_robot_checkpoint_is_excluded_and_checked_checkpoint_is_allowed(self):
        self.world.robot = [3, 2]
        self.world.devices[1]['checked'] = True
        self.assertFalse(self.world.fire(3, 2)[0])
        self.assertTrue(self.world.fire(14, 2)[0])
        for _ in range(2):
            self.assertTrue(self.world.random_fire()[0])
        self.assertFalse(self.world.random_fire()[0])
        self.assertNotIn((3, 2), {(f['x'], f['y']) for f in self.world.snapshot()['fires']})

    def test_first_start_independent_25_percent_threshold_and_no_movement(self):
        self.random.side_effect = [0.0, 0.249999, 0.25, 0.99]
        state = self.world.start()[2]
        self.assertEqual([(f['x'], f['y']) for f in state['fires']], CELLS[:2])
        self.assertEqual(self.random.call_count, 4)
        self.assertEqual(state['robot'], [1, 1])
        self.assertEqual(state['steps'], 0)
        self.assertEqual(state['events'], [])
        self.assertFalse(any(d['checked'] for d in state['devices']))
        self.assertEqual([c['status'] for c in state['incidents']], ['alerted', 'alerted'])
        self.assertEqual(state['metrics']['replans'], 0)

    def test_get_pause_resume_and_repeated_start_do_not_roll_again_reset_does(self):
        self.random.return_value = 0.0
        self.world.snapshot()
        self.world.pause()
        self.assertEqual(self.random.call_count, 0)
        self.world.start()
        self.assertEqual(self.random.call_count, 4)
        self.world.start()
        self.world.pause()
        self.world.start()
        self.assertEqual(self.random.call_count, 4)
        self.assertEqual(len(self.world.snapshot()['fires']), 4)
        self.world.reset()
        self.assertEqual(self.world.snapshot()['fires'], [])
        self.world.start()
        self.assertEqual(self.random.call_count, 8)
        self.assertEqual([f['id'] for f in self.world.snapshot()['fires']], ['F1', 'F2', 'F3', 'F4'])

    def test_start_roll_skips_existing_fire_and_robot_without_toggling(self):
        self.world.fire(3, 2)
        self.world.robot = [14, 2]
        self.random.return_value = 0.0
        state = self.world.start()[2]
        self.assertEqual({(f['x'], f['y']) for f in state['fires']}, {(3,2), (3,9), (14,9)})
        self.assertEqual(self.random.call_count, 2)
        self.assertEqual(state['fires'][0]['id'], 'F1')

    def test_concurrent_starts_roll_once(self):
        self.random.return_value = 0.0
        results = []
        threads = [threading.Thread(target=lambda: results.append(self.world.start())) for _ in range(8)]
        for thread in threads: thread.start()
        for thread in threads: thread.join(5)
        self.assertTrue(all(not t.is_alive() for t in threads))
        self.assertEqual(len(results), 8)
        self.assertTrue(all(r[0] for r in results))
        self.assertEqual(self.random.call_count, 4)
        self.assertEqual(len(self.world.snapshot()['incidents']), 4)

    def test_fire_checkpoint_checked_from_safe_neighbor_continues_without_ack(self):
        self.assertTrue(self.world.fire(3, 2)[0])
        self.world.start()
        for _ in range(20):
            state = self.world.step()[2]
            if state['events']: break
        self.assertEqual(state['robot'], [3, 1])
        self.assertTrue(state['devices'][0]['checked'])
        self.assertEqual(state['mode'], 'running')
        self.assertEqual(state['incidents'][0]['status'], 'photo_pending')
        self.assertTrue(self.world.photo_complete(1, state['events'][0]['id'])[0])
        for _ in range(100):
            before = self.world.snapshot()
            if before['mode'] != 'running': break
            state = self.world.step()[2]
            self.assertLessEqual(sum(abs(a-b) for a,b in zip(state['robot'],before['robot'])), 1)
        self.assertEqual(state['mode'], 'complete')
        self.assertEqual(state['metrics']['devices_checked'], 4)
        self.assertEqual(state['incidents'][0]['status'], 'photographed')
        self.assertEqual(len(state['events']), 1)
        self.assertNotIn([3, 2], state['trail'])
        self.assertFalse(self.world.is_walkable(3, 2))
        before = self.world.snapshot()
        self.world.fire_ack(1, 'F1')
        self.assertEqual(self.world.snapshot()['trail'], before['trail'])

    def test_all_four_fires_complete_without_entering_any_fire_or_ack(self):
        self.random.return_value = 0.0
        self.world.start()
        for _ in range(150):
            state = self.world.snapshot()
            if state['mode'] != 'running': break
            self.world.step()
        self.assertEqual(state['mode'], 'complete')
        self.assertTrue(all(d['checked'] for d in state['devices']))
        self.assertTrue(all(f['observed'] for f in state['fires']))
        self.assertEqual(len(state['events']), 4)
        self.assertTrue(all(c['status'] == 'photo_pending' for c in state['incidents']))
        self.assertTrue(all(tuple(p) not in CELLS for p in state['trail']))
        self.assertEqual(len(state['trail']), state['steps'] + 1)

    def test_fault_photo_preserved_and_repeat_fire_does_not_recheck_device(self):
        self.world.fault('D1')
        self.world.fire(3, 2)
        self.world.robot = [3, 1]
        self.world.start()
        state = self.world.step()[2]
        self.assertEqual([e['category'] for e in state['events']], ['fire', 'device'])
        self.assertEqual(state['steps'], 0)
        self.world.fire(3, 2)
        self.world.fire(3, 2)
        state = self.world.step()[2]
        self.assertEqual([e['category'] for e in state['events']], ['fire', 'device'])
        self.assertEqual(state['metrics']['devices_checked'], 1)
        self.assertEqual(state['patrol']['deferred_fire_ids'], ['F2'])

    def test_unreachable_checkpoint_still_pauses_safely(self):
        self.world.fire(3, 2)
        self.world.obstacles = [[3,1], [4,2], [3,3], [2,2]]
        state = self.world.start()[2]
        self.assertEqual(state['mode'], 'paused')
        for _ in range(150):
            if state['mode'] != 'running':
                break
            state = self.world.step()[2]
        self.assertEqual(state['mode'], 'paused')
        self.assertTrue(state['navigation']['waiting'])
        self.assertEqual(state['path'], [])
        self.assertEqual(state['events'], [])
        self.assertEqual([d['checked'] for d in state['devices']], [False, False, False, False])

    def test_zero_fire_roll_preserves_ordered_48_step_round_trip(self):
        self.world.start()
        for _ in range(100):
            state = self.world.snapshot()
            if state['mode'] != 'running': break
            self.world.step()
        self.assertEqual((state['mode'], state['steps']), ('complete', 48))
        self.assertEqual(state['fires'], [])
        self.assertEqual(len(state['trail']), 49)
        self.assertEqual(state['metrics']['completion_pct'], 100)
