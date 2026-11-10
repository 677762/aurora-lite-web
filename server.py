"""AURORA Lite：Python 权威状态、HTTP 服务、BFS、手动/自动巡检与火情观察。

职责边界（D1—D6 + C3 静态服务）：
- `World` 保存合同第 3 节的完整初始状态，是所有后续阶段的唯一权威状态源。
- D2 提供 `is_walkable()` 与 `bfs()`：四邻等权、固定上右下左顺序，只读地图。
- D3 提供 `move()` 与 `reset()`：手动移动一格、按合同恢复初始场景；reset 不替换锁。
- D4 提供 `start()`、`pause()`、`step()`：每次 step 最多移动一格，后端无自动计时器。
- D5 提供 `fire()` 与 `random_fire()`：按检查点顺序，安全邻格观察并产生一次拍照请求。
- D6 提供 `obstacle()` 与 `fault()`：动态障碍切换与设备故障切换，编辑后即时安全重规划。
- `GET /api/state` 只读返回原始状态快照。
- C3 仅公开首页、样式和绘图脚本的固定 GET/HEAD 路径，不公开仓库目录。
- 所有方法（含 GET/HEAD）共用同一请求体校验：超过 65536 字节返回 413；合法长度的请求体
  在读走后再响应，保证同一连接上的后续请求不被残留字节污染。
- 未知路径 404、已实现路径的不支持方法 405、非法请求体 400、意外错误 500；
  错误形状统一为 `{"ok": false, "message": "中文说明"}`，任何错误都不改变 World。
- 500 只向浏览器返回通用说明，异常细节仅写入服务端 stderr。

依赖：仅 Python 标准库。
"""

from __future__ import annotations

from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import RLock
from urllib.parse import urlsplit
import argparse
import json
import time
from copy import deepcopy
import random
import select
import sys
import traceback

WIDTH = 18
HEIGHT = 12
STATIC_ROOT = Path(__file__).resolve().parent / "static"
# Exact public URLs only: no user-controlled filesystem paths or directory listing.
STATIC_RESOURCES = {
    "/": ("index.html", "text/html"),
    "/index.html": ("index.html", "text/html"),
    "/style.css": ("style.css", "text/css"),
    "/app.js": ("app.js", "text/javascript"),
}
START = (1, 1)

# 合同第 1 节：固定墙、设备坐标与名称。顺序即快照中的返回顺序。
WALLS = (
    (6, 2), (6, 3), (6, 4), (6, 5),
    (11, 1), (11, 2), (11, 3),
    (8, 7), (9, 7), (10, 7), (11, 7),
    (4, 8), (4, 9), (4, 10),
    (15, 5), (15, 6), (15, 7), (15, 8),
)
DEVICES = (
    {"id": "D1", "name": "设备1", "x": 3, "y": 2, "fault": False, "checked": False},
    {"id": "D2", "name": "设备2", "x": 3, "y": 9, "fault": False, "checked": False},
    {"id": "D3", "name": "设备3", "x": 14, "y": 9, "fault": False, "checked": False},
    {"id": "D4", "name": "设备4", "x": 14, "y": 2, "fault": False, "checked": False},
)

# 合同第 4 节：四邻等权，固定邻居顺序 上、右、下、左。
DIRECTIONS = ((0, -1), (1, 0), (0, 1), (-1, 0))

# 手动移动的方向名区分大小写（合同第 2、4 节）。
MOVE_DELTAS = {"up": (0, -1), "right": (1, 0), "down": (0, 1), "left": (-1, 0)}

# 已实现的 API 路径：错误方法返回 405；其他路径仍为 404。
IMPLEMENTED_PATHS = frozenset({
    "/api/patrol/config", "/api/patrol/next", "/api/patrol/depart",
    "/api/state", "/api/move", "/api/reset",
    "/api/start", "/api/pause", "/api/step",
    "/api/fire", "/api/random-fire",
    "/api/obstacle", "/api/fault",
    "/api/photo/complete", "/api/fire/ack",
})

COMPLETE_MESSAGE = "本轮已按顺序巡检并返回初始位置；已过点的新火情留待下一轮。"
MAX_TRAIL_POINTS = 1000  # D8：轨迹最多保留最新 1000 个位置


def _device_order(device) -> int:
    """设备 ID（D1…）的数字序号，用于同距离时的确定性排序。"""
    identifier = device.get("id")
    if isinstance(identifier, str) and identifier[1:].isdigit():
        return int(identifier[1:])
    return 10 ** 9


def _fire_order(fire) -> int:
    """火情 ID（F1…）的数字序号，用于同距离时的确定性排序。"""
    identifier = fire.get("id")
    if isinstance(identifier, str) and identifier[1:].isdigit():
        return int(identifier[1:])
    return 10 ** 9


def _is_positive_int(value) -> bool:
    """严格正整数：拒绝 bool、浮点、字符串、None。"""
    return type(value) is int and value > 0


def _as_point(value) -> tuple[int, int] | None:
    """接受含两个整数的 list/tuple；bool、浮点、数字字符串等一律视为非法。"""
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        return None
    x, y = value
    if type(x) is not int or type(y) is not int:
        return None
    return (x, y)


def _reconstruct_route(previous, end) -> list[list[int]]:
    """从 BFS 前驱表回溯出 起点→终点 的新坐标对数组。"""
    route: list[list[int]] = []
    current: tuple[int, int] | None = end
    while current is not None:
        route.append([current[0], current[1]])
        current = previous[current]
    route.reverse()
    return route

START_FIRE_PROBABILITY = 0.25

MAX_BODY_BYTES = 65536  # 合同第 2 节：超过 65536 字节的请求体返回 413
DRAIN_LIMIT_BYTES = 1024 * 1024  # 413 前最多丢弃这么多字节，避免连接被 RST 打断
DRAIN_TIMEOUT_SECONDS = 0.2


class World:
    """唯一权威状态；所有读取经同一把锁，快照为深复制。"""

    def __init__(self) -> None:
        self._lock = RLock()
        self.scene_id = 1
        self.width = WIDTH
        self.height = HEIGHT
        self.walls = [list(cell) for cell in WALLS]
        self.obstacles: list[list[int]] = []
        self.fires: list[dict] = []
        self.incidents: list[dict] = []
        self.robot = list(START)
        self.mode = "idle"
        self.steps = 0
        self.devices = [dict(device) for device in DEVICES]
        self.target: str | None = None
        self.target_kind: str | None = None
        self.path: list[list[int]] = []
        self.logs: list[str] = []
        self.events: list[dict] = []
        self.event_seq = 0
        self.next_fire_id = 1
        self.trail: list[list[int]] = [list(START)]
        self.trail_truncated = False
        self.replans = 0
        self._startup_fire_checked = False
        self._auto_requested = False
        self._reset_patrol_unlocked()

    def _reset_patrol_unlocked(self) -> None:
        self.patrol_config = dict(mode="cycle", rounds=5, fire_rule="per_round",
                                  fire_probability=25, rest_seconds=6)
        self.round_id = 0
        self._patrol_phase = "ready"
        self._depart_at = None
        self._round_start_steps = 0
        self._round_event_start = 0
        self._round_history = []

    def configure_patrol(self, mode, rounds, fire_rule, fire_probability, rest_seconds):
        with self._lock:
            if (mode not in ("single", "cycle") or fire_rule not in ("off", "first_start", "per_round")
                    or type(rounds) is not int or not 1 <= rounds <= 20
                    or (mode == "single" and rounds != 1)
                    or type(fire_probability) is not int or not 0 <= fire_probability <= 100
                    or type(rest_seconds) is not int or not 0 <= rest_seconds <= 60):
                return False, "巡检配置无效：轮数 1–20，概率 0–100%，停靠 0–60 秒。", None
            if self.round_id:
                return False, "本场景已经开始巡检，请重置后再修改配置。", None
            self.patrol_config = dict(mode=mode, rounds=rounds, fire_rule=fire_rule,
                                      fire_probability=fire_probability, rest_seconds=rest_seconds)
            return True, "巡检配置已保存。", self._snapshot_unlocked()

    def _draw_round_fires_unlocked(self) -> None:
        rule = self.patrol_config["fire_rule"]
        draw = rule == "per_round" or (rule == "first_start" and not self._startup_fire_checked)
        self._startup_fire_checked = True
        if draw:
            for x, y in self._fire_candidates_unlocked():
                if random.random() < self.patrol_config["fire_probability"] / 100:
                    self._add_fire_unlocked(x, y)

    def _has_next_round_unlocked(self) -> bool:
        return self.patrol_config["mode"] == "cycle" and 0 < self.round_id < self.patrol_config["rounds"]

    def next_round(self, scene_id, round_id):
        with self._lock:
            if (not _is_positive_int(scene_id) or not _is_positive_int(round_id)
                    or scene_id != self.scene_id):
                return False, "场景或轮号无效。", None
            if round_id == self.round_id - 1:
                return True, "该轮已完成切换，未重复启动。", self._snapshot_unlocked()
            if (round_id != self.round_id or not self._has_next_round_unlocked()
                    or self.mode != "complete" or self.robot != list(START)
                    or not all(d["checked"] for d in self.devices)
                    or not self._auto_requested):
                return False, "本轮尚未返程完成、已暂停或没有下一轮。", None
            if any(c["status"] == "photo_pending" for c in self.incidents):
                return False, "仍有照片未完成上报，请先重试照片。", None
            # Retain any late, unobserved fire for the next ordered visit.
            self.fires = [f for f in self.fires if not f["observed"]]
            for device in self.devices:
                device["checked"] = False
            self.round_id += 1
            self._round_start_steps = self.steps
            self._round_event_start = self.event_seq
            self._draw_round_fires_unlocked()
            self._plan_next_unlocked()
            self._patrol_phase = "resting"
            self.mode = "paused"
            self._depart_at = int(time.time() * 1000) + self.patrol_config["rest_seconds"] * 1000
            self.logs.append(f"上一轮模拟结果已归档；第 {self.round_id} 轮火情已准备，在初始位置停靠 {self.patrol_config['rest_seconds']} 秒。归档不代表灭火或人工确认。")
            return True, "下一轮已准备，正在停靠。", self._snapshot_unlocked()

    def depart(self, scene_id, round_id):
        """Timer departure may not revive a paused/reset/advanced patrol."""
        with self._lock:
            if (not _is_positive_int(scene_id) or not _is_positive_int(round_id)
                    or scene_id != self.scene_id or round_id != self.round_id
                    or self._patrol_phase != "resting" or not self._auto_requested):
                return False, "停靠状态已变化或自动巡检已暂停，请刷新状态。", None
            return self.start()

    def _patrol_snapshot_unlocked(self):
        checked = {(d["x"], d["y"]) for d in self.devices if d["checked"]}
        return {"config": dict(self.patrol_config), "round_id": self.round_id,
                "phase": self._patrol_phase, "depart_at": self._depart_at,
                "auto_requested": self._auto_requested,
                "history": deepcopy(self._round_history),
                "deferred_fire_ids": [f["id"] for f in self.fires
                                      if not f["observed"] and (f["x"], f["y"]) in checked]}

    def snapshot(self) -> dict:
        """返回与内部状态无共享引用的深复制，调用方修改不会影响 World。"""
        with self._lock:
            return self._snapshot_unlocked()

    def move(self, direction) -> tuple[bool, str, dict | None]:
        """手动移动一格；成功返回 (True, 消息, 同锁快照)，失败返回 (False, 消息, None)。"""
        with self._lock:
            if self.mode == "running":
                return False, "自动巡检运行中，请先暂停再手动移动。", None
            if not isinstance(direction, str) or direction not in MOVE_DELTAS:
                return False, "无效方向；仅支持 up、down、left、right。", None
            dx, dy = MOVE_DELTAS[direction]
            target = (self.robot[0] + dx, self.robot[1] + dy)
            if not self._walkable_unlocked(target):
                return False, "前方有墙、障碍或火情危险区，不能进入。", None
            self._auto_requested = False
            self.robot = [target[0], target[1]]
            self.steps += 1
            self._append_trail_unlocked()
            if self.mode == "complete":
                self.mode = "paused"
            self.logs.append(f"手动移动到 ({target[0]}, {target[1]})。")
            self._refresh_plan_unlocked()
            return True, "手动移动成功。", self._snapshot_unlocked()

    def reset(self) -> tuple[bool, str, dict]:
        """按合同恢复初始场景，scene_id 在当前值上 +1；保留同一把 RLock。"""
        with self._lock:
            self.scene_id += 1
            self.walls = [list(cell) for cell in WALLS]
            self.obstacles = []
            self.fires = []
            self.incidents = []
            self.robot = list(START)
            self.mode = "idle"
            self.steps = 0
            self.devices = [dict(device) for device in DEVICES]
            self.target = None
            self.target_kind = None
            self.path = []
            self.logs = []
            self.events = []
            self.event_seq = 0
            self.next_fire_id = 1
            self.trail = [list(START)]
            self.trail_truncated = False
            self.replans = 0
            self._startup_fire_checked = False
            self._auto_requested = False
            self._reset_patrol_unlocked()
            return True, "场景已重置。", self._snapshot_unlocked()

    def start(self) -> tuple[bool, str, dict]:
        """Start/resume the current round without rerolling or skipping checkpoints."""
        with self._lock:
            if self.mode == "running":
                return True, "自动巡检已在运行。", self._snapshot_unlocked()
            self._auto_requested = True
            if self.round_id == 0:
                self.round_id = 1
                self._round_start_steps = self.steps
                self._round_event_start = self.event_seq
                self._draw_round_fires_unlocked()
            if self._patrol_phase == "resting" and time.time() * 1000 < self._depart_at:
                return True, "正在初始位置停靠，沿用本轮火情。", self._snapshot_unlocked()
            self._patrol_phase = "active"
            self._depart_at = None
            status = self._plan_next_unlocked()
            if status == "ok":
                self.mode = "running"
                self.logs.append(f"第 {self.round_id} 轮自动巡检已启动：目标 {self.target}。")
                return True, "自动巡检已启动。", self._snapshot_unlocked()
            if status == "complete":
                return True, COMPLETE_MESSAGE, self._snapshot_unlocked()
            return True, "当前顺序目标不可达，等待道路恢复。", self._snapshot_unlocked()

    def pause(self) -> tuple[bool, str, dict]:
        """running 改为 paused；其他模式保持不变且不重复记日志。"""
        with self._lock:
            self._auto_requested = False
            if self.mode == "running":
                self.mode = "paused"
                self.logs.append("自动巡检已暂停。")
                return True, "已暂停自动巡检。", self._snapshot_unlocked()
            return True, "当前不在自动巡检状态，模式保持不变。", self._snapshot_unlocked()

    def step(self) -> tuple[bool, str, dict | None]:
        """执行一次自动巡检：先验证/重算计划，最多移动一格；非 running 返回失败。"""
        with self._lock:
            if self.mode != "running":
                return False, "自动巡检未在运行，无法步进。", None
            status = self._ensure_plan_unlocked()
            if status == "complete":
                return True, COMPLETE_MESSAGE, self._snapshot_unlocked()
            if status == "paused":
                return True, "目标不可达，已安全暂停。", self._snapshot_unlocked()
            if self.target_kind == "home":
                self._move_one_step_unlocked()
                return self._finish_step_unlocked(self._plan_next_unlocked(), "正在返回初始位置。")
            if self.target_kind == "fire":
                return self._step_fire_unlocked()
            return self._step_device_unlocked()

    def _move_one_step_unlocked(self) -> None:
        if len(self.path) > 1:
            nxt = self.path[1]
            self.robot = [nxt[0], nxt[1]]
            self.steps += 1
            self._append_trail_unlocked()

    def _append_trail_unlocked(self) -> None:
        """真实位移后追加坐标；超过 1000 点时丢弃最旧点并永久标记截断。"""
        self.trail.append([self.robot[0], self.robot[1]])
        if len(self.trail) > MAX_TRAIL_POINTS:
            del self.trail[0]
            self.trail_truncated = True

    def _finish_step_unlocked(self, status: str, message: str) -> tuple[bool, str, dict]:
        if status == "complete":
            return True, COMPLETE_MESSAGE, self._snapshot_unlocked()
        if status == "paused":
            return True, "目标不可达，已安全暂停。", self._snapshot_unlocked()
        return True, message, self._snapshot_unlocked()

    def _step_fire_unlocked(self) -> tuple[bool, str, dict]:
        fire = self._target_fire_unlocked()
        if fire is None:
            return self._finish_step_unlocked(self._plan_next_unlocked(), "目标火情已不存在。")
        self._move_one_step_unlocked()
        if self._is_safe_fire_neighbor_unlocked(fire):
            self._observe_fire_unlocked(fire)
            return self._finish_step_unlocked(
                self._plan_next_unlocked(), f"已观察火情 {fire['id']}，等待照片。")
        route = self._fire_route_unlocked(fire)
        if not route:
            self._pause_unreachable_unlocked()
            return True, "目标不可达，已安全暂停。", self._snapshot_unlocked()
        self.path = [list(cell) for cell in route]
        return True, "已自动前进一格。", self._snapshot_unlocked()

    def _step_device_unlocked(self) -> tuple[bool, str, dict]:
        device = self._target_device_unlocked()
        if device is None:
            return self._finish_step_unlocked(self._plan_next_unlocked(), "目标设备已不存在。")
        self._move_one_step_unlocked()
        if self.robot == [device["x"], device["y"]]:
            self._complete_device_unlocked(device)
            return self._finish_step_unlocked(
                self._plan_next_unlocked(), f"已巡检设备：{device['name']}。")
        route = self.bfs((self.robot[0], self.robot[1]),
                         (device["x"], device["y"]))
        if not route:
            self._pause_unreachable_unlocked()
            return True, "目标不可达，已安全暂停。", self._snapshot_unlocked()
        self.path = [list(cell) for cell in route]
        return True, "已自动前进一格。", self._snapshot_unlocked()

    def _unchecked_devices_unlocked(self) -> list[dict]:
        return [device for device in self.devices if not device["checked"]]

    def _target_device_unlocked(self) -> dict | None:
        if self.target is None or self.target_kind != "device":
            return None
        return next((device for device in self.devices
                     if device["id"] == self.target), None)

    def _choose_device_unlocked(self) -> tuple[dict | None, list[list[int]]]:
        """未检查设备中按「最短可达、ID 数字序号」选择目标；无则 (None, [])。"""
        origin = (self.robot[0], self.robot[1])
        reachable = []
        for device in self.devices:
            if device["checked"]:
                continue
            route = self.bfs(origin, (device["x"], device["y"]))
            if route:
                reachable.append((len(route), _device_order(device), device, route))
        if not reachable:
            return None
        reachable.sort(key=lambda item: (item[0], item[1]))
        _, _, device, route = reachable[0]
        return device, route

    def _choose_fire_unlocked(self, pending_fires) -> tuple[dict, list[list[int]]] | None:
        """未观察火情中按「最短安全邻格路线、数字 ID」选择；无则 None。"""
        best = None
        for fire in pending_fires:
            route = self._fire_route_unlocked(fire)
            if not route:
                continue
            key = (len(route), _fire_order(fire))
            if best is None or key < best[0]:
                best = (key, fire, route)
        if best is None:
            return None
        return best[1], best[2]

    def _fire_route_unlocked(self, fire: dict) -> list[list[int]]:
        """到火点可通行四邻格的最短路线；等距按到达格 (y,x) 升序。"""
        origin = (self.robot[0], self.robot[1])
        candidates = []
        for dx, dy in DIRECTIONS:
            cell = (fire["x"] + dx, fire["y"] + dy)
            if not self._inside_unlocked(cell) or not self._walkable_unlocked(cell):
                continue
            route = self.bfs(origin, cell)
            if route:
                candidates.append((len(route), cell[1], cell[0], route))
        if not candidates:
            return []
        candidates.sort(key=lambda item: (item[0], item[1], item[2]))
        return [list(cell) for cell in candidates[0][3]]

    def _is_safe_fire_neighbor_unlocked(self, fire: dict) -> bool:
        return (abs(self.robot[0] - fire["x"])
                + abs(self.robot[1] - fire["y"])) == 1

    def _target_fire_unlocked(self) -> dict | None:
        if self.target is None or self.target_kind != "fire":
            return None
        return next((fire for fire in self.fires if fire["id"] == self.target), None)

    def _plan_next_unlocked(self) -> str:
        """Only the earliest unchecked device is eligible; then physically return home."""
        pending = sorted(self._unchecked_devices_unlocked(), key=_device_order)
        if pending:
            device = pending[0]
            fire = next((f for f in self.fires
                         if (f["x"], f["y"]) == (device["x"], device["y"])), None)
            if fire is not None:
                route = self._fire_route_unlocked(fire)
                if not route:
                    self._set_paused_fire_unlocked(fire)
                    return "paused"
                self.target, self.target_kind = fire["id"], "fire"
            else:
                route = self.bfs(tuple(self.robot), (device["x"], device["y"]))
                if not route:
                    self._set_paused_device_unlocked(device)
                    return "paused"
                self.target, self.target_kind = device["id"], "device"
            self.path = [list(cell) for cell in route]
            return "ok"
        if self.robot != list(START):
            route = self.bfs(tuple(self.robot), tuple(START))
            was_waiting = self.mode == "paused" and self.target_kind == "home" and not self.path
            self.target, self.target_kind, self.path = "START", "home", route
            if route:
                return "ok"
            self.mode = "paused"
            if not was_waiting:
                self.logs.append("返回初始位置的道路不可达，等待道路恢复；本轮尚未结束。")
            return "paused"
        self._set_complete_unlocked()
        return "complete"

    def _set_complete_unlocked(self) -> None:
        was_complete = self.mode == "complete"
        self.mode = "complete"
        self.target = self.target_kind = None
        self.path = []
        if self.round_id:
            self._patrol_phase = "finished"
            if not any(r["round_id"] == self.round_id for r in self._round_history):
                self._round_history.append({
                    "round_id": self.round_id,
                    "steps": self.steps - self._round_start_steps,
                    "end_robot": list(self.robot),
                    "devices": deepcopy(self.devices),
                    "fires": deepcopy(self.fires),
                    "event_ids": [e["id"] for e in self.events if e["id"] > self._round_event_start],
                })
        if not self._has_next_round_unlocked():
            self._auto_requested = False
        if not was_complete:
            self.logs.append(f"第 {self.round_id} 轮已按顺序巡检并返回初始位置。")

    def _set_paused_fire_unlocked(self, fire: dict) -> None:
        already = (self.mode == "paused" and self.target == fire["id"]
                   and self.target_kind == "fire" and not self.path)
        self.mode = "paused"
        self.target = fire["id"]
        self.target_kind = "fire"
        self.path = []
        if not already:
            self.logs.append(
                f"火情 {fire['id']} 的安全观察点均不可达，请清理道路。")

    def _set_paused_device_unlocked(self, device: dict) -> None:
        already = (self.mode == "paused" and self.target == device["id"]
                   and self.target_kind == "device" and not self.path)
        self.mode = "paused"
        self.target = device["id"]
        self.target_kind = "device"
        self.path = []
        if not already:
            self.logs.append(f"{device['name']} 不可达，请清理道路。")

    def _pause_unreachable_unlocked(self) -> None:
        self._plan_next_unlocked()

    def _ensure_plan_unlocked(self) -> str:
        return self._plan_next_unlocked()

    def _observe_fire_unlocked(self, fire: dict) -> None:
        fire["observed"] = True
        self.event_seq += 1
        event_id = self.event_seq
        self.events.append({
            "id": event_id,
            "type": "photo_required",
            "round_id": self.round_id,
            "category": "fire",
            "fire_id": fire["id"],
            "device_id": None,
            "name": f"火情 {fire['id']}",
            "x": fire["x"],
            "y": fire["y"],
        })
        incident = next((item for item in self.incidents
                         if item["fire_id"] == fire["id"]), None)
        if incident is not None:
            incident["status"] = "photo_pending"
            incident["photo_event_id"] = event_id
        self.logs.append(f"已在安全位置观察火情 {fire['id']}，等待生成照片。")
        # The burning checkpoint is inspected from the safe observation cell.
        # Never route back into the fire or wait for a human acknowledgement.
        device = next((item for item in self.devices
                       if (item["x"], item["y"]) == (fire["x"], fire["y"])), None)
        if device is not None and not device["checked"]:
            self._complete_device_unlocked(device)
            self.logs.append(f"检查点 {device['id']} 已在安全邻格完成检查；继续巡检。")

    def _add_incident_unlocked(self, fire: dict) -> None:
        """新增火点时立即建立 alerted 案件，坐标固定为火点坐标。"""
        self.incidents.append({
            "id": fire["id"],
            "fire_id": fire["id"],
            "x": fire["x"],
            "y": fire["y"],
            "status": "alerted",
            "photo_event_id": None,
        })

    def _add_fire_unlocked(self, x: int, y: int) -> dict:
        """Caller validates the checkpoint; create one fire and its case."""
        fire = {"id": f"F{self.next_fire_id}", "x": x, "y": y, "observed": False}
        self.next_fire_id += 1
        self.fires.append(fire)
        device = next(item for item in self.devices if (item["x"], item["y"]) == (x, y))
        self.logs.append(f"检查点 {device['id']} 出现火情 {fire['id']}，请前往安全邻格观察。")
        self._add_incident_unlocked(fire)
        return fire

    def fire(self, x, y) -> tuple[bool, str, dict | None]:
        """同格有火则清除，否则新增 observed=false 火点；成功后即时重规划。"""
        with self._lock:
            if type(x) is not int or type(y) is not int:
                return False, "火点坐标必须是整数。", None
            if not (0 <= x < self.width and 0 <= y < self.height):
                return False, "火点坐标超出地图范围。", None
            existing = next((fire for fire in self.fires
                             if fire["x"] == x and fire["y"] == y), None)
            if existing is not None:
                before_plan = self._plan_signature_unlocked()
                incident = next((item for item in self.incidents
                                 if item["fire_id"] == existing["id"]), None)
                if incident is not None and incident["status"] != "cleared":
                    incident["status"] = "cleared"
                self.fires.remove(existing)
                self.logs.append(f"火情 {existing['id']} 已清除。")
                self._reselect_after_edit_unlocked(before_plan)
                return True, f"已清除火情 {existing['id']}。", self._snapshot_unlocked()
            if not self._can_place_fire_unlocked((x, y)):
                return False, "火情只能发生在未被机器人占用、尚未起火的检查点。", None
            before_plan = self._plan_signature_unlocked()
            fire = self._add_fire_unlocked(x, y)
            self._reselect_after_edit_unlocked(before_plan)
            return True, f"已新增火情 {fire['id']}。", self._snapshot_unlocked()

    def random_fire(self, rng=None) -> tuple[bool, str, dict | None]:
        """从当前可用检查点中随机新增一个火点；无合法格返回失败。"""
        with self._lock:
            candidates = self._fire_candidates_unlocked()
            if not candidates:
                return False, "没有可起火的检查点：均已起火或被机器人占用。", None
            chooser = rng if rng is not None else random
            x, y = chooser.choice(candidates)
            before_plan = self._plan_signature_unlocked()
            fire = self._add_fire_unlocked(x, y)
            self._reselect_after_edit_unlocked(before_plan)
            return True, f"已新增火情 {fire['id']}。", self._snapshot_unlocked()

    def obstacle(self, x, y) -> tuple[bool, str, dict | None]:
        """切换动态障碍；成功后立即在当前 robot 处重选目标与路径。"""
        with self._lock:
            if type(x) is not int or type(y) is not int:
                return False, "障碍坐标必须是整数。", None
            if not (0 <= x < self.width and 0 <= y < self.height):
                return False, "障碍坐标超出地图范围。", None
            cell = (x, y)
            if cell in {(item[0], item[1]) for item in self.walls}:
                return False, "固定墙不可编辑。", None
            existing = next((item for item in self.obstacles
                             if (item[0], item[1]) == cell), None)
            if existing is not None:
                before_plan = self._plan_signature_unlocked()
                self.obstacles.remove(existing)
                self.logs.append(f"已移除障碍 ({x}, {y})。")
                self._reselect_after_edit_unlocked(before_plan)
                return True, f"已移除障碍 ({x}, {y})。", self._snapshot_unlocked()
            if (cell == (self.robot[0], self.robot[1])
                    or any((device["x"], device["y"]) == cell
                           for device in self.devices)
                    or any((fire["x"], fire["y"]) == cell
                           for fire in self.fires)):
                return False, "该格不可放置障碍。", None
            before_plan = self._plan_signature_unlocked()
            self.obstacles.append([x, y])
            self.logs.append(f"已添加障碍 ({x}, {y})，自动巡检将重新规划。")
            self._reselect_after_edit_unlocked(before_plan)
            return True, f"已添加障碍 ({x}, {y})。", self._snapshot_unlocked()

    def fault(self, device_id) -> tuple[bool, str, dict | None]:
        """切换尚未 checked 设备的 fault；不改变目标、路径或事件。"""
        with self._lock:
            if not isinstance(device_id, str):
                return False, "设备编号必须是字符串。", None
            device = next((item for item in self.devices
                           if item["id"] == device_id), None)
            if device is None:
                return False, "设备不存在。", None
            if device["checked"]:
                return False, "该设备已巡检，不能切换故障状态。", None
            device["fault"] = not device["fault"]
            if device["fault"]:
                self.logs.append(f"{device['name']} 已标记为模拟故障。")
            else:
                self.logs.append(f"{device['name']} 的模拟故障已恢复。")
            return True, "设备故障状态已更新。", self._snapshot_unlocked()

    def photo_complete(self, scene_id, event_id) -> tuple[bool, str, dict | None]:
        """记录火情照片完成；photo_pending → photographed，允许幂等重试。"""
        with self._lock:
            if not _is_positive_int(scene_id) or not _is_positive_int(event_id):
                return False, "scene_id 与 event_id 必须是正整数。", None
            if scene_id != self.scene_id:
                return False, "场景编号不匹配。", None
            event = next((item for item in self.events
                          if item.get("id") == event_id), None)
            if (event is None or event.get("type") != "photo_required"
                    or event.get("category") != "fire"):
                return False, "事件不存在或不是火情拍照事件。", None
            incident = next((item for item in self.incidents
                             if item["fire_id"] == event.get("fire_id")), None)
            if incident is None or incident["status"] == "cleared":
                return False, "火情案件不存在或已清除。", None
            if incident["photo_event_id"] != event_id:
                return False, "事件与火情案件不匹配。", None
            if incident["status"] not in ("photo_pending", "photographed",
                                          "acknowledged"):
                return False, "火情案件尚未进入拍照流程。", None
            if incident["status"] == "photo_pending":
                incident["status"] = "photographed"
                self.logs.append(f"火情 {incident['fire_id']} 的照片已完成上报。")
            return True, "照片完成状态已记录。", self._snapshot_unlocked()

    def fire_ack(self, scene_id, fire_id) -> tuple[bool, str, dict | None]:
        """人工确认已查看照片；photographed → acknowledged，重复确认幂等。"""
        with self._lock:
            if not _is_positive_int(scene_id):
                return False, "scene_id 必须是正整数。", None
            if not isinstance(fire_id, str):
                return False, "fire_id 必须是字符串。", None
            if scene_id != self.scene_id:
                return False, "场景编号不匹配。", None
            incident = next((item for item in self.incidents
                             if item["fire_id"] == fire_id), None)
            if incident is None or incident["status"] not in ("photographed",
                                                              "acknowledged"):
                return False, "火情案件不存在或尚未完成照片。", None
            if incident["status"] == "photographed":
                incident["status"] = "acknowledged"
                self.logs.append(f"火情 {fire_id} 的照片已人工确认。")
            return True, "火情照片已确认。", self._snapshot_unlocked()

    def _fire_candidates_unlocked(self) -> list[tuple[int, int]]:
        occupied = {(cell[0], cell[1]) for cell in self.walls}
        occupied |= {(cell[0], cell[1]) for cell in self.obstacles}
        occupied.add((self.robot[0], self.robot[1]))
        occupied |= {(fire["x"], fire["y"]) for fire in self.fires}
        checkpoints = {(device["x"], device["y"]) for device in self.devices}
        return sorted((cell for cell in checkpoints
                       if self._inside_unlocked(cell) and cell not in occupied),
                      key=lambda cell: (cell[1], cell[0]))

    def _can_place_fire_unlocked(self, cell) -> bool:
        return cell in self._fire_candidates_unlocked()

    def _plan_signature_unlocked(self):
        """(target_kind, target, path 深复制)，用于 replans 精确比较。"""
        return (self.target_kind, self.target, [list(cell) for cell in self.path])

    def _reselect_after_edit_unlocked(self, before_plan) -> None:
        """编辑成功后立即重选目标；计划三元组实际改变时 replans 恰好 +1。"""
        previous_mode = self.mode
        resting = self._patrol_phase == "resting"
        status = self._plan_next_unlocked()
        if self._plan_signature_unlocked() != before_plan:
            self.replans += 1
        if resting:
            self.mode = "paused"
            return
        if status == "complete":
            return
        if self._auto_requested or previous_mode == "running":
            self.mode = "running" if status == "ok" else "paused"
            return
        if previous_mode == "complete":
            self.mode = "paused"
            return
        self.mode = previous_mode

    def _complete_device_unlocked(self, device: dict) -> None:
        device["checked"] = True
        self.logs.append(f"已巡检设备：{device['name']}。")
        if device.get("fault"):
            self._emit_device_event_unlocked(device)

    def _emit_device_event_unlocked(self, device: dict) -> None:
        """异常设备首次完成检查时生成一次 device 类 photo_required。"""
        self.event_seq += 1
        self.events.append({
            "id": self.event_seq,
            "type": "photo_required",
            "round_id": self.round_id,
            "category": "device",
            "fire_id": None,
            "device_id": device["id"],
            "name": device["name"],
            "x": device["x"],
            "y": device["y"],
        })

    def _refresh_plan_unlocked(self) -> None:
        """手动移动后刷新已有待办计划；无目标时不得遗留旧 path。"""
        if self.target is None or self.target_kind is None:
            self.path = []
            return
        if self.target_kind == "home":
            self.path = self.bfs(tuple(self.robot), tuple(START))
            return
        if self.target_kind == "fire":
            fire = next((item for item in self.fires
                         if item.get("id") == self.target), None)
            if fire is None or fire["observed"]:
                self.path = []
                return
            self.path = self._fire_route_unlocked(fire)
            return
        if self.target_kind == "device":
            device = next((d for d in self.devices if d.get("id") == self.target), None)
            if device is None:
                self.path = []
                return
            self.path = self.bfs((self.robot[0], self.robot[1]),
                                 (device["x"], device["y"]))
            return
        self.path = []

    def _metrics_unlocked(self) -> dict:
        """从权威状态派生 metrics；只有 replans 是累计值。"""
        total = len(self.devices)
        checked = sum(1 for device in self.devices if device["checked"])
        completion = 100 if total == 0 else round(100 * checked / total)
        return {
            "steps": self.steps,
            "devices_checked": checked,
            "devices_total": total,
            "completion_pct": completion,
            "fires_active": len(self.fires),
            "fire_photos_requested": sum(1 for fire in self.fires if fire["observed"]),
            "replans": self.replans,
        }

    def _navigation_unlocked(self) -> dict:
        """Read-only reachability, including blocked tasks while others run."""
        pending_cells = {(d["x"], d["y"]) for d in self.devices if not d["checked"]}
        pending_fires = [f for f in self.fires if (f["x"], f["y"]) in pending_cells]
        blocked = [{"kind": "fire", "id": f["id"]} for f in pending_fires
                   if not self._fire_route_unlocked(f)]
        fire_cells = {(f["x"], f["y"]) for f in pending_fires}
        origin = tuple(self.robot)
        blocked.extend({"kind": "device", "id": d["id"]}
                       for d in self.devices if not d["checked"]
                       and (d["x"], d["y"]) not in fire_cells
                       and not self.bfs(origin, (d["x"], d["y"])))
        if self.target_kind == "home" and not self.bfs(origin, tuple(START)):
            blocked.append({"kind": "home", "id": "START"})
        trapped = not any(self._walkable_unlocked((origin[0] + dx, origin[1] + dy))
                          for dx, dy in DIRECTIONS)
        return {"waiting": self.mode == "paused" and self._auto_requested and self._patrol_phase != "resting",
                "trapped": trapped, "blocked": blocked}

    def _snapshot_unlocked(self) -> dict:
        """调用方需持有锁；返回与内部状态无共享引用的深复制。"""
        return {
            "scene_id": self.scene_id,
            "width": self.width,
            "height": self.height,
            "walls": [list(cell) for cell in self.walls],
            "obstacles": [list(cell) for cell in self.obstacles],
            "fires": [dict(fire) for fire in self.fires],
            "incidents": [dict(incident) for incident in self.incidents],
            "robot": list(self.robot),
            "mode": self.mode,
            "steps": self.steps,
            "devices": [dict(device) for device in self.devices],
            "target": self.target,
            "target_kind": self.target_kind,
            "path": [list(cell) for cell in self.path],
            "logs": list(self.logs),
            "events": [dict(event) for event in self.events],
            "trail": [list(cell) for cell in self.trail],
            "trail_truncated": self.trail_truncated,
            "metrics": self._metrics_unlocked(),
            "navigation": self._navigation_unlocked(),
            "patrol": self._patrol_snapshot_unlocked(),
        }

    def is_walkable(self, x, y) -> bool:
        """界内且非墙、动态障碍或任意现存火格；设备格可通行。非法类型返回 False。"""
        if type(x) is not int or type(y) is not int:
            return False
        with self._lock:
            return self._walkable_unlocked((x, y))

    def bfs(self, start, goal) -> list[list[int]]:
        """四邻等权最短路；返回含起点与终点的新坐标对数组，无路或非法输入返回 []。"""
        start_point = _as_point(start)
        goal_point = _as_point(goal)
        if start_point is None or goal_point is None:
            return []
        # 整次搜索持有同一把锁，保证读取到一致的地图（RLock 允许嵌套读取）。
        with self._lock:
            blocked = self._blocked_cells_unlocked()
            if not self._inside_unlocked(start_point) or not self._inside_unlocked(goal_point):
                return []
            if start_point in blocked or goal_point in blocked:
                return []
            if start_point == goal_point:
                return [[start_point[0], start_point[1]]]
            previous: dict[tuple[int, int], tuple[int, int] | None] = {start_point: None}
            queue = deque([start_point])
            while queue:
                current = queue.popleft()
                for dx, dy in DIRECTIONS:
                    nxt = (current[0] + dx, current[1] + dy)
                    if (not self._inside_unlocked(nxt)
                            or nxt in blocked or nxt in previous):
                        continue
                    previous[nxt] = current
                    if nxt == goal_point:
                        return _reconstruct_route(previous, nxt)
                    queue.append(nxt)
            return []

    def _inside_unlocked(self, point) -> bool:
        x, y = point
        return 0 <= x < self.width and 0 <= y < self.height

    def _blocked_cells_unlocked(self) -> set[tuple[int, int]]:
        """墙、动态障碍与所有现存火格（含 observed=True）。调用方需持有锁。"""
        blocked = {(cell[0], cell[1]) for cell in self.walls}
        blocked.update((cell[0], cell[1]) for cell in self.obstacles)
        blocked.update((fire["x"], fire["y"]) for fire in self.fires)
        return blocked

    def _walkable_unlocked(self, point) -> bool:
        if not self._inside_unlocked(point):
            return False
        return point not in self._blocked_cells_unlocked()


class AuroraServer(ThreadingHTTPServer):
    """持有本服务对应 World 的 ThreadingHTTPServer。"""

    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 64

    def __init__(self, server_address, handler_class, world: World) -> None:
        self.world = world
        super().__init__(server_address, handler_class)


class _AuroraHandler(BaseHTTPRequestHandler):
    server_version = "AuroraLite/0.1"
    protocol_version = "HTTP/1.1"
    timeout = 10
    _response_started = False

    # --- 响应工具 ---------------------------------------------------------

    def log_message(self, format, *args):  # noqa: A002 - 与基类签名保持一致
        """本演示不需要逐请求访问日志；未处理异常由 _record_exception 记录。"""

    def _send_json(self, payload: dict, status: int = 200, *, with_body: bool = True,
                   close: bool = False) -> None:
        # 先序列化再发头：序列化失败时仍可回 500，而不会留下半截响应。
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._response_started = True
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        if close:
            self.send_header("Connection", "close")
            self.close_connection = True
        self.end_headers()
        if with_body:
            self.wfile.write(data)

    def _error(self, status: int, message: str, *, with_body: bool = True,
               close: bool = False) -> None:
        self._send_json({"ok": False, "message": message}, status,
                        with_body=with_body, close=close)

    def _record_exception(self) -> None:
        """只写服务端 stderr；绝不把异常文本放进 HTTP 响应。"""
        try:
            path = urlsplit(self.path).path
        except Exception:  # noqa: BLE001 - 记录本身不能再次抛出
            path = "<unknown>"
        try:
            stream = sys.stderr
            if stream is None:
                return
            stream.write(f"[aurora] 未处理异常：{self.command} {path}\n")
            traceback.print_exc(file=stream)
        except Exception:  # noqa: BLE001 - 日志不可用时宁可静默
            pass

    def _server_error(self, *, head_only: bool = False) -> None:
        self._record_exception()
        self.close_connection = True
        if self._response_started:
            return  # 响应已开始，无法再补一个完整的 500
        try:
            self._error(500, "服务器内部错误，请稍后重试。",
                        with_body=not head_only, close=True)
        except Exception:  # noqa: BLE001 - 连接已坏时无法再回应
            pass

    # --- 请求体处理 -------------------------------------------------------

    def _declared_length(self) -> int | None:
        raw = self.headers.get("Content-Length")
        if raw is None:
            return 0
        try:
            value = int(raw)
        except (TypeError, ValueError):
            return None
        return value if value >= 0 else None

    def _discard_body(self, length: int) -> bool:
        remaining = length
        while remaining > 0:
            chunk = self.rfile.read(min(remaining, MAX_BODY_BYTES))
            if not chunk:
                return False
            remaining -= len(chunk)
        return True

    def _read_body(self, length: int) -> bytes | None:
        """读取恰好 length 字节；连接提前结束则返回 None。"""
        chunks: list[bytes] = []
        remaining = length
        while remaining > 0:
            chunk = self.rfile.read(min(remaining, MAX_BODY_BYTES))
            if not chunk:
                return None
            remaining -= len(chunk)
            chunks.append(chunk)
        return b"".join(chunks)

    def _drain_available(self) -> None:
        """关闭连接前读走已到达的字节，降低 RST 丢弃响应的概率。"""
        timeout = DRAIN_TIMEOUT_SECONDS
        try:
            while select.select([self.connection], [], [], timeout)[0]:
                if not self.connection.recv(MAX_BODY_BYTES):
                    break
                # 第一次等待后立即排空，不额外阻塞。
                timeout = 0.0
        except (OSError, ValueError):
            pass

    def _reject_body(self, *, head_only: bool = False) -> bool:
        """在路径分发前完成请求体校验；通过时把正文存入 self._body。"""
        self._body = b""
        with_body = not head_only
        if self.headers.get("Transfer-Encoding"):
            self._drain_available()
            self._error(400, "不支持分块传输，请使用 Content-Length。",
                        with_body=with_body, close=True)
            return True
        length = self._declared_length()
        if length is None:
            self._error(400, "Content-Length 无效。", with_body=with_body, close=True)
            return True
        if length > MAX_BODY_BYTES:
            if length <= DRAIN_LIMIT_BYTES:
                self._discard_body(length)
            else:
                self._drain_available()
            self._error(413, "请求体过大，最多允许 65536 字节。",
                        with_body=with_body, close=True)
            return True
        data = self._read_body(length)
        if data is None:
            # 请求体不完整：必须停止分发，不能把半截请求当成合法业务请求。
            self._error(400, "请求体不完整，连接已关闭。",
                        with_body=with_body, close=True)
            return True
        self._body = data
        return False

    def _json_object(self) -> dict | None:
        """把 self._body 解析为 JSON 对象；失败时发送 400 并返回 None。"""
        if not self._body:
            self._error(400, "请求体不能为空，必须是 JSON 对象。")
            return None
        try:
            text = self._body.decode("utf-8")
        except UnicodeDecodeError:
            self._error(400, "请求体必须使用 UTF-8 编码。")
            return None
        try:
            payload = json.loads(text)
        except (ValueError, RecursionError):
            self._error(400, "JSON 数据格式错误。")
            return None
        if not isinstance(payload, dict):
            self._error(400, "请求体必须是 JSON 对象。")
            return None
        return payload

    # --- 方法分发 ---------------------------------------------------------

    def _static_resource(self, path: str, *, head_only: bool) -> None:
        filename, mime = STATIC_RESOURCES[path]
        try:
            data = (STATIC_ROOT / filename).read_bytes()
        except FileNotFoundError:
            self._error(404, "资源不存在。", with_body=not head_only)
            return
        self._response_started = True
        self.send_response(200)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if not head_only:
            self.wfile.write(data)

    def _serve(self, *, head_only: bool) -> None:
        self._response_started = False
        try:
            if self._reject_body(head_only=head_only):
                return
            path = urlsplit(self.path).path
            if path in STATIC_RESOURCES:
                self._static_resource(path, head_only=head_only)
                return
            if path == "/api/state":
                payload = self.server.world.snapshot()  # type: ignore[attr-defined]
                self._send_json(payload, with_body=not head_only)
                return
            if path in IMPLEMENTED_PATHS:
                self._error(405, "该接口不支持此请求方法。", with_body=not head_only)
                return
            self._error(404, "接口或资源不存在。", with_body=not head_only)
        except Exception:  # noqa: BLE001 - 统一转 500，细节只写服务端日志
            self._server_error(head_only=head_only)

    def do_GET(self) -> None:
        self._serve(head_only=False)

    def do_HEAD(self) -> None:
        self._serve(head_only=True)

    def do_POST(self) -> None:
        self._response_started = False
        try:
            if self._reject_body():
                return
            path = urlsplit(self.path).path
            if path in ("/api/patrol/config", "/api/patrol/next", "/api/patrol/depart"):
                payload = self._json_object()
                if payload is None:
                    return
                expected = ({"mode", "rounds", "fire_rule", "fire_probability", "rest_seconds"}
                            if path.endswith("config") else {"scene_id", "round_id"})
                if set(payload) != expected:
                    self._error(400, "巡检请求字段不完整或包含多余字段。")
                    return
                action = {"/api/patrol/config": self.server.world.configure_patrol,
                          "/api/patrol/next": self.server.world.next_round,
                          "/api/patrol/depart": self.server.world.depart}[path]
                ok, message, state = action(**payload)
                if not ok:
                    self._error(400, message)
                    return
                self._send_json({"ok": True, "message": message, "state": state})
                return
            if path in ("/api/start", "/api/pause", "/api/step"):
                payload = self._json_object()
                if payload is None:
                    return
                if payload:
                    self._error(400, "该接口不接受参数，请发送空对象 {}。")
                    return
                world = self.server.world  # type: ignore[attr-defined]
                action = {"/api/start": world.start, "/api/pause": world.pause,
                          "/api/step": world.step}[path]
                ok, message, state = action()
                if not ok:
                    self._error(400, message)
                    return
                self._send_json({"ok": True, "message": message, "state": state})
                return
            if path == "/api/move":
                payload = self._json_object()
                if payload is None:
                    return
                if set(payload) != {"direction"}:
                    self._error(400, "请求必须且只能包含 direction 字段。")
                    return
                ok, message, state = self.server.world.move(payload.get("direction"))  # type: ignore[attr-defined]
                if not ok:
                    self._error(400, message)
                    return
                self._send_json({"ok": True, "message": message, "state": state})
                return
            if path == "/api/reset":
                payload = self._json_object()
                if payload is None:
                    return
                if payload:
                    self._error(400, "reset 不接受参数，请发送空对象 {}。")
                    return
                ok, message, state = self.server.world.reset()  # type: ignore[attr-defined]
                self._send_json({"ok": True, "message": message, "state": state})
                return
            if path == "/api/fire":
                payload = self._json_object()
                if payload is None:
                    return
                if set(payload) != {"x", "y"}:
                    self._error(400, "请求必须且只能包含 x、y 字段。")
                    return
                ok, message, state = self.server.world.fire(  # type: ignore[attr-defined]
                    payload.get("x"), payload.get("y"))
                if not ok:
                    self._error(400, message)
                    return
                self._send_json({"ok": True, "message": message, "state": state})
                return
            if path == "/api/random-fire":
                payload = self._json_object()
                if payload is None:
                    return
                if payload:
                    self._error(400, "该接口不接受参数，请发送空对象 {}。")
                    return
                ok, message, state = self.server.world.random_fire()  # type: ignore[attr-defined]
                if not ok:
                    self._error(400, message)
                    return
                self._send_json({"ok": True, "message": message, "state": state})
                return
            if path == "/api/obstacle":
                payload = self._json_object()
                if payload is None:
                    return
                if set(payload) != {"x", "y"}:
                    self._error(400, "请求必须且只能包含 x、y 字段。")
                    return
                ok, message, state = self.server.world.obstacle(  # type: ignore[attr-defined]
                    payload.get("x"), payload.get("y"))
                if not ok:
                    self._error(400, message)
                    return
                self._send_json({"ok": True, "message": message, "state": state})
                return
            if path == "/api/fault":
                payload = self._json_object()
                if payload is None:
                    return
                if set(payload) != {"device_id"}:
                    self._error(400, "请求必须且只能包含 device_id 字段。")
                    return
                ok, message, state = self.server.world.fault(  # type: ignore[attr-defined]
                    payload.get("device_id"))
                if not ok:
                    self._error(400, message)
                    return
                self._send_json({"ok": True, "message": message, "state": state})
                return
            if path == "/api/photo/complete":
                payload = self._json_object()
                if payload is None:
                    return
                if set(payload) != {"scene_id", "event_id"}:
                    self._error(400, "请求必须且只能包含 scene_id、event_id 字段。")
                    return
                ok, message, state = self.server.world.photo_complete(  # type: ignore[attr-defined]
                    payload.get("scene_id"), payload.get("event_id"))
                if not ok:
                    self._error(400, message)
                    return
                self._send_json({"ok": True, "message": message, "state": state})
                return
            if path == "/api/fire/ack":
                payload = self._json_object()
                if payload is None:
                    return
                if set(payload) != {"scene_id", "fire_id"}:
                    self._error(400, "请求必须且只能包含 scene_id、fire_id 字段。")
                    return
                ok, message, state = self.server.world.fire_ack(  # type: ignore[attr-defined]
                    payload.get("scene_id"), payload.get("fire_id"))
                if not ok:
                    self._error(400, message)
                    return
                self._send_json({"ok": True, "message": message, "state": state})
                return
            if path == "/api/state" or path in STATIC_RESOURCES:
                self._error(405, "该资源只支持 GET 或 HEAD。")
                return
            self._error(404, "接口不存在或尚未实现。")
        except Exception:  # noqa: BLE001
            self._server_error()

    def _other_method(self) -> None:
        self._response_started = False
        try:
            if self._reject_body():
                return
            path = urlsplit(self.path).path
            if path in IMPLEMENTED_PATHS or path in STATIC_RESOURCES:
                self._error(405, "该接口不支持此请求方法。")
                return
            self._error(404, "接口不存在或尚未实现。")
        except Exception:  # noqa: BLE001
            self._server_error()

    def __getattr__(self, name):
        """未显式定义的 HTTP 方法（PROPFIND、BREW 等）统一走 JSON 405/404。

        基类的 handle_one_request 在缺少 do_<METHOD> 时返回 HTML 501；这里让任意
        do_* 查找回落到 _other_method，仍是共用请求体检查 → 405/404，绝不返回 HTML。
        """
        if name.startswith("do_"):
            return self._other_method
        raise AttributeError(name)

    # 显式列出的方法仅为可读性；任何其他 do_* 方法由 __getattr__ 回落。
    do_PUT = do_DELETE = do_PATCH = do_OPTIONS = do_TRACE = do_CONNECT = _other_method


def create_server(host: str = "127.0.0.1", port: int = 8000,
                  world: World | None = None) -> ThreadingHTTPServer:
    """绑定端口并返回服务器；不启动 serve_forever，不阻塞调用方。"""
    return AuroraServer((host, port), _AuroraHandler, world if world is not None else World())


def _port_argument(value: str) -> int:
    """CLI 端口：仅接受 ASCII 数字组成的 1–65535 整数。"""
    if not (value.isascii() and value.isdigit()):
        raise argparse.ArgumentTypeError("端口必须是 1–65535 的整数。")
    port = int(value)
    if not 1 <= port <= 65535:
        raise argparse.ArgumentTypeError("端口必须是 1–65535 的整数。")
    return port


def _build_argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="server.py",
        description="AURORA Lite 二维智能巡检教学仿真服务。",
    )
    parser.add_argument("--host", default="127.0.0.1",
                        help="监听地址（默认 127.0.0.1）")
    parser.add_argument("--port", type=_port_argument, default=8000,
                        help="监听端口，1–65535（默认 8000）")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_argument_parser().parse_args(argv)
    httpd = create_server(args.host, args.port)
    host, port = httpd.server_address[:2]
    print(f"AURORA Lite 服务已启动：http://{host}:{port}  （按 Ctrl+C 停止）", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n服务已停止。", flush=True)
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
