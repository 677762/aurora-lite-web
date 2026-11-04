"""D2 验收测试：World.is_walkable 与 World.bfs。

覆盖合同第 4 节与 D2 任务单：
- 可通行判定：整数、界内、非墙/障碍/任意现存火格；设备格可通行；非法类型 False。
- BFS：四邻等权、上右下左固定顺序、最短路线、同点单格、无路/越界/阻挡端点返回 []。
- observed=True 的火格仍然禁行。
- 不修改 World 状态，返回值不与输入或内部状态共享引用，地图变化后重新计算。
"""

import unittest

from server import HEIGHT, WALLS, WIDTH, World

WALL_SET = {tuple(cell) for cell in WALLS}


class WalkableTests(unittest.TestCase):
    def setUp(self):
        self.world = World()

    def test_open_and_edge_cells_are_walkable(self):
        # 合同只有 18 格固定墙，边界格本身可通行；越界由坐标范围排除。
        self.assertTrue(self.world.is_walkable(1, 1))
        self.assertTrue(self.world.is_walkable(1, 2))
        self.assertTrue(self.world.is_walkable(0, 0))
        self.assertTrue(self.world.is_walkable(17, 11))

    def test_only_fixed_walls_block_initially(self):
        for x in range(WIDTH):
            for y in range(HEIGHT):
                self.assertEqual(self.world.is_walkable(x, y), (x, y) not in WALL_SET)

    def test_all_fixed_walls_block(self):
        for x, y in WALLS:
            self.assertFalse(self.world.is_walkable(x, y), (x, y))

    def test_devices_are_walkable(self):
        for device in self.world.devices:
            self.assertTrue(self.world.is_walkable(device["x"], device["y"]))

    def test_obstacle_blocks_and_reopens(self):
        self.world.obstacles.append([2, 1])
        self.assertFalse(self.world.is_walkable(2, 1))
        self.world.obstacles.remove([2, 1])
        self.assertTrue(self.world.is_walkable(2, 1))

    def test_fire_blocks_even_when_observed(self):
        self.world.fires = [{"id": "F1", "x": 2, "y": 1, "observed": True}]
        self.assertFalse(self.world.is_walkable(2, 1))
        self.world.fires[0]["observed"] = False
        self.assertFalse(self.world.is_walkable(2, 1))

    def test_out_of_bounds(self):
        for x, y in ((-1, 1), (18, 1), (1, -1), (1, 12), (18, 12)):
            self.assertFalse(self.world.is_walkable(x, y), (x, y))

    def test_invalid_types_are_not_walkable(self):
        for x, y in ((True, 1), (1, False), (1.0, 1), ("1", 1), (None, 1), ([1], 1)):
            self.assertFalse(self.world.is_walkable(x, y), (x, y))


class BfsTests(unittest.TestCase):
    def setUp(self):
        self.world = World()

    def assert_route(self, route, start, goal):
        self.assertTrue(route, "route should not be empty")
        self.assertEqual(route[0], list(start))
        self.assertEqual(route[-1], list(goal))
        seen = set()
        for cell in route:
            point = tuple(cell)
            self.assertNotIn(point, WALL_SET, "route crosses a wall")
            self.assertNotIn(point, seen, "route repeats a cell")
            seen.add(point)
        for first, second in zip(route, route[1:]):
            self.assertEqual(
                abs(first[0] - second[0]) + abs(first[1] - second[1]), 1,
                "route must move one cardinal step",
            )

    def test_same_walkable_point_is_single_cell(self):
        self.assertEqual(self.world.bfs((1, 1), (1, 1)), [[1, 1]])
        self.assertEqual(self.world.bfs([3, 2], [3, 2]), [[3, 2]])  # 设备格
        self.assertEqual(self.world.bfs([1, 1], (1, 1)), [[1, 1]])  # list 与 tuple 混用

    def test_straight_shortest_path(self):
        self.assertEqual(self.world.bfs((1, 1), (3, 1)), [[1, 1], [2, 1], [3, 1]])

    def test_fixed_neighbor_order_up_right_down_left(self):
        # 三组等长路线分别证明：上先于右、右先于下、下先于左。
        self.assertEqual(self.world.bfs((1, 1), (2, 0)), [[1, 1], [1, 0], [2, 0]])
        self.assertEqual(self.world.bfs((1, 1), (2, 2)), [[1, 1], [2, 1], [2, 2]])
        self.assertEqual(self.world.bfs((1, 1), (0, 2)), [[1, 1], [1, 2], [0, 2]])

    def test_route_is_deterministic(self):
        first = self.world.bfs((1, 1), (9, 1))
        second = self.world.bfs((1, 1), (9, 1))
        self.assertEqual(first, second)

    def test_avoids_fixed_wall_and_is_shortest(self):
        route = self.world.bfs((1, 2), (9, 2))
        self.assert_route(route, (1, 2), (9, 2))
        self.assertNotIn([6, 2], route)
        self.assertEqual(len(route), 11)  # 曼哈顿距离 8，绕墙至少多 2 步

    def test_avoids_dynamic_obstacle(self):
        # 上邻先于下邻，因此固定选择绕上方的等长路线。
        self.world.obstacles.append([2, 1])
        self.assertEqual(
            self.world.bfs((1, 1), (3, 1)),
            [[1, 1], [1, 0], [2, 0], [3, 0], [3, 1]],
        )

    def test_avoids_fire_and_observed_fire(self):
        for observed in (False, True):
            self.world.fires = [{"id": "F1", "x": 2, "y": 1, "observed": observed}]
            route = self.world.bfs((1, 1), (3, 1))
            self.assertNotIn([2, 1], route)
            self.assertEqual(len(route), 5)
            self.assert_route(route, (1, 1), (3, 1))

    def test_devices_are_passable(self):
        route = self.world.bfs((1, 1), (3, 2))
        self.assert_route(route, (1, 1), (3, 2))
        self.assertIn([3, 2], route)

    def test_same_blocked_point_returns_empty(self):
        self.assertEqual(self.world.bfs((6, 2), (6, 2)), [])
        self.world.fires = [{"id": "F1", "x": 2, "y": 1, "observed": True}]
        self.assertEqual(self.world.bfs((2, 1), (2, 1)), [])

    def test_unreachable_returns_empty(self):
        # 用动态障碍封死 (1,1) 的四个邻格：上、右、下、左。
        self.world.obstacles.extend([[1, 0], [2, 1], [1, 2], [0, 1]])
        self.assertEqual(self.world.bfs((1, 1), (3, 1)), [])
        self.assertTrue(self.world.is_walkable(1, 1))

    def test_blocked_endpoints_return_empty(self):
        self.assertEqual(self.world.bfs((6, 2), (1, 1)), [])
        self.assertEqual(self.world.bfs((1, 1), (6, 2)), [])
        self.world.obstacles.append([2, 1])
        self.assertEqual(self.world.bfs((1, 1), (2, 1)), [])

    def test_out_of_bounds_endpoints_return_empty(self):
        for start, goal in (((-1, 1), (1, 1)), ((1, 1), (18, 1)),
                            ((1, 1), (1, 12)), ((1, -1), (1, 1))):
            self.assertEqual(self.world.bfs(start, goal), [], (start, goal))

    def test_invalid_shapes_and_types_return_empty(self):
        valid = (1, 1)
        for bad in ("1,1", [1], [1, 1, 1], (1.0, 1), (True, 1), {"x": 1, "y": 1}, None):
            self.assertEqual(self.world.bfs(bad, valid), [], bad)
            self.assertEqual(self.world.bfs(valid, bad), [], bad)

    def test_inputs_are_not_mutated(self):
        start, goal = [1, 1], [3, 1]
        self.world.bfs(start, goal)
        self.assertEqual(start, [1, 1])
        self.assertEqual(goal, [3, 1])

    def test_does_not_change_world_state(self):
        before = self.world.snapshot()
        self.world.bfs((1, 1), (14, 9))
        self.assertEqual(self.world.snapshot(), before)

    def test_returns_independent_copies(self):
        before = self.world.snapshot()
        first = self.world.bfs((1, 1), (3, 1))
        second = self.world.bfs((1, 1), (3, 1))
        self.assertIsNot(first, second)
        self.assertIsNot(first[0], second[0])
        first[0][0] = 99
        first.append([9, 9])
        self.assertEqual(second, [[1, 1], [2, 1], [3, 1]])
        self.assertEqual(self.world.bfs((1, 1), (3, 1)), [[1, 1], [2, 1], [3, 1]])
        self.assertEqual(self.world.snapshot(), before)

    def test_recomputes_after_map_change(self):
        self.assertEqual(self.world.bfs((1, 1), (3, 1)), [[1, 1], [2, 1], [3, 1]])
        self.world.obstacles.append([2, 1])
        detour = self.world.bfs((1, 1), (3, 1))
        self.assertEqual(len(detour), 5)
        self.assertNotIn([2, 1], detour)
        self.world.obstacles.remove([2, 1])
        self.assertEqual(self.world.bfs((1, 1), (3, 1)), [[1, 1], [2, 1], [3, 1]])

    def test_map_dimensions_match_contract(self):
        self.assertEqual((WIDTH, HEIGHT), (18, 12))


if __name__ == "__main__":
    unittest.main()
