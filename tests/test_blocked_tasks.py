"""Reachable work, blocked waiting, and explicit user interruption."""
import unittest
from unittest.mock import patch
from server import World

class BlockedTasksTests(unittest.TestCase):
    def setUp(self):
        p = patch('server.random.random', return_value=.99)
        p.start(); self.addCleanup(p.stop)
        self.w = World()

    def finish_available(self):
        for _ in range(180):
            s = self.w.snapshot()
            if s['mode'] != 'running': return s
            self.w.step()
        self.fail('patrol did not settle')

    def surround_d3(self):
        for p in [(3,8),(3,10),(2,9)]: self.assertTrue(self.w.obstacle(*p)[0])

    def test_isolated_d3_keeps_other_three_and_never_reports_complete(self):
        self.surround_d3(); self.w.start(); s=self.finish_available()
        self.assertEqual([d['id'] for d in s['devices'] if d['checked']], ['D1','D2','D4'])
        self.assertEqual(s['mode'],'paused')
        self.assertEqual(s['metrics']['completion_pct'],75)
        self.assertTrue(s['navigation']['waiting'])
        self.assertEqual(s['navigation']['blocked'],[{'kind':'device','id':'D3'}])
        before=self.w.snapshot(); self.assertFalse(self.w.step()[0]); self.assertEqual(before,self.w.snapshot())

    def test_user_partition_fire_unreachable_does_not_block_left_devices(self):
        for y in [0,1,6,7,8,9,10,11]: self.w.obstacle(6,y)
        self.w.fire(14,9); s=self.w.start()[2]
        self.assertEqual((s['mode'],s['target']),('running','D1'))
        s=self.finish_available()
        self.assertEqual([d['id'] for d in s['devices'] if d['checked']],['D1','D3'])
        self.assertEqual(s['events'],[])
        self.assertFalse(s['fires'][0]['observed'])
        self.assertTrue(s['navigation']['waiting'])
        self.assertEqual(s['navigation']['blocked'],[{'kind':'fire','id':'F1'},{'kind':'device','id':'D2'}])

    def test_clearing_obstacle_resumes_waiting_without_moving_or_reroll(self):
        self.surround_d3(); self.w.start(); before=self.finish_available()
        s=self.w.obstacle(3,8)[2]
        self.assertEqual(s['mode'],'running'); self.assertFalse(s['navigation']['waiting'])
        self.assertEqual(s['steps'],before['steps']); self.assertEqual(s['robot'],before['robot'])
        s=self.finish_available(); self.assertEqual((s['mode'],s['metrics']['devices_checked']),('complete',4))
        self.assertEqual(s['fires'],[])

    def test_manual_pause_cancels_waiting_resume(self):
        self.surround_d3(); self.w.start(); self.finish_available(); self.w.pause()
        self.assertFalse(self.w.snapshot()['navigation']['waiting'])
        s=self.w.obstacle(3,8)[2]; self.assertEqual(s['mode'],'paused')
        self.assertEqual(s['metrics']['devices_checked'],3)

    def test_robot_trapped_then_one_exit_resumes(self):
        self.w.start()
        for p in [(1,0),(2,1),(1,2),(0,1)]: self.w.obstacle(*p)
        s=self.w.snapshot(); self.assertTrue(s['navigation']['trapped']); self.assertTrue(s['navigation']['waiting'])
        self.assertEqual(s['steps'],0)
        s=self.w.obstacle(2,1)[2]; self.assertEqual(s['mode'],'running')
        self.assertFalse(s['navigation']['trapped']); self.assertEqual(self.finish_available()['mode'],'complete')

    def test_single_exit_into_dead_end_waits_without_wandering(self):
        for p in [(1,0),(1,2),(0,1),(2,0),(2,2),(3,1)]: self.w.obstacle(*p)
        s=self.w.start()[2]; self.assertTrue(s['navigation']['waiting']); self.assertFalse(s['navigation']['trapped'])
        self.assertEqual(s['steps'],0); self.assertEqual(s['path'],[])

    def test_restored_fire_preempts_normal_task_and_keeps_safe_cell(self):
        self.surround_d3(); self.w.fire(3,9); s=self.w.start()[2]
        self.assertEqual(s['target'],'D1')
        s=self.w.obstacle(3,8)[2]; self.assertEqual((s['target_kind'],s['target']),('fire','F1'))
        s=self.finish_available(); self.assertEqual(s['mode'],'complete'); self.assertNotIn([3,9],s['trail'])

    def test_reachable_fire_still_precedes_ordinary_checkpoints(self):
        self.surround_d3(); self.w.fire(3,9); self.w.fire(14,9)
        s=self.w.start()[2]; self.assertEqual(s['target'],'F2')
        s=self.finish_available(); self.assertEqual(s['metrics']['devices_checked'],3)
        self.assertEqual([f['observed'] for f in s['fires']],[False,True])

    def test_reset_and_manual_move_cancel_waiting(self):
        self.surround_d3(); self.w.start(); self.finish_available()
        for direction in ['up','right','down','left']:
            if self.w.move(direction)[0]: break
        self.assertFalse(self.w.snapshot()['navigation']['waiting'])
        s=self.w.reset()[2]; self.assertEqual(s['navigation'],{'waiting':False,'trapped':False,'blocked':[]})

    def test_idle_edits_never_arm_autonomous_resume(self):
        self.surround_d3(); self.w.obstacle(3,8)
        s=self.w.snapshot(); self.assertEqual(s['mode'],'idle'); self.assertFalse(s['navigation']['waiting'])

    def test_waiting_get_is_read_only_and_snapshot_isolated(self):
        self.surround_d3(); self.w.start(); before=self.finish_available()
        for _ in range(5): self.assertEqual(self.w.snapshot(),before)
        before['navigation']['blocked'].clear()
        self.assertTrue(self.w.snapshot()['navigation']['blocked'])
