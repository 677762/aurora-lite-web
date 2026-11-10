#!/usr/bin/env python3
"""对本次新建的 Aurora 测试服务/容器做真实 HTTP 冒烟验证。

用法：python tests/smoke_http.py [base_url]
默认 http://127.0.0.1:18000。只应指向测试容器/临时服务，禁止操作现有用户预览。
使用标准库；明确的超时、有限的就绪重试，失败时非零退出。
"""

import json
import sys
import time
import urllib.error
import urllib.request

DEFAULT_BASE = "http://127.0.0.1:18000"
REQUEST_TIMEOUT = 5
READY_TIMEOUT = 30
READY_INTERVAL = 0.5


def fail(message):
    print(f"SMOKE FAIL: {message}", file=sys.stderr)
    return 1


def http(base, path, method="GET", payload=None, state=None):
    data = None
    headers = {}
    if method == "POST":
        control = state["control"]
        headers.update({"X-Aurora-Instance": control["instance_id"],
                        "X-Aurora-Scene": str(state["scene_id"]),
                        "X-Aurora-Revision": str(control["revision"]),
                        "X-Aurora-Client": "http-smoke"})
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(base + path, data=data, method=method,
                                     headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT) as response:
            return response.status, response.headers, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.headers, error.read()


def wait_ready(base):
    deadline = time.monotonic() + READY_TIMEOUT
    last_error = "尚未收到响应"
    while time.monotonic() < deadline:
        try:
            status, _, body = http(base, "/api/state")
            if status == 200:
                state = json.loads(body)
                if state.get("mode") == "idle" and state.get("robot") == [1, 1]:
                    return state
                last_error = "状态尚未初始化"
            else:
                last_error = f"GET /api/state 返回 {status}"
        except (urllib.error.URLError, TimeoutError, ConnectionError,
                json.JSONDecodeError) as error:
            last_error = str(error)
        time.sleep(READY_INTERVAL)
    raise RuntimeError(f"服务在 {READY_TIMEOUT} 秒内未就绪：{last_error}")


def main():
    base = (sys.argv[1] if len(sys.argv) > 1 else DEFAULT_BASE).rstrip("/")
    if not base.startswith(("http://", "https://")):
        return fail(f"base URL 必须以 http:// 或 https:// 开头：{base}")

    try:
        state = wait_ready(base)
    except RuntimeError as error:
        return fail(str(error))

    checks = 0

    def check(condition, message):
        nonlocal checks
        if not condition:
            raise AssertionError(message)
        checks += 1

    try:
        check(state["robot"] == [1, 1], f"初始 robot 应为 [1,1]，实际 {state['robot']}")
        check(state["steps"] == 0, f"初始 steps 应为 0，实际 {state['steps']}")
        check(state["mode"] == "idle", f"初始 mode 应为 idle，实际 {state['mode']}")
        config = state["patrol"]["config"]
        check(config == {
            "mode": "cycle",
            "rounds": 5,
            "fire_rule": "per_round",
            "fire_probability": 25,
            "rest_seconds": 6,
        }, f"默认巡检配置不符：{config}")
        check(state["patrol"]["round_id"] == 0, "初始 round_id 应为 0")

        status, headers, body = http(base, "/")
        check(status == 200, f"GET / 返回 {status}")
        check("text/html" in headers.get("Content-Type", ""), "首页 Content-Type 不是 HTML")
        check(b"AURORA LITE" in body and b"<canvas" in body, "首页缺少标题或画布")

        status, headers, body = http(base, "/style.css")
        check(status == 200, f"GET /style.css 返回 {status}")
        check("text/css" in headers.get("Content-Type", ""), "样式 Content-Type 不是 CSS")
        check(b":root" in body, "样式表内容异常")

        status, headers, body = http(base, "/app.js")
        check(status == 200, f"GET /app.js 返回 {status}")
        check("javascript" in headers.get("Content-Type", ""),
              "脚本 Content-Type 不是 JavaScript")
        check(b"/api/state" in body, "前端脚本缺少 /api/state 调用")

        status, _, body = http(base, "/api/move", "POST", {"direction": "right"}, state)
        check(status == 200, f"POST /api/move 返回 {status}")
        moved = json.loads(body)
        check(moved.get("ok") is True, "移动响应 ok 不为 true")
        moved_state = moved["state"]
        check(moved_state["robot"] == [2, 1],
              f"右移后 robot 应为 [2,1]，实际 {moved_state['robot']}")
        check(moved_state["steps"] == 1, f"右移后 steps 应为 1，实际 {moved_state['steps']}")
        check("metrics" in moved_state and "incidents" in moved_state
              and "trail" in moved_state, "成功响应缺少完整 state 字段")

        old_scene = moved_state["scene_id"]
        status, _, body = http(base, "/api/reset", "POST", {}, moved_state)
        check(status == 200, f"POST /api/reset 返回 {status}")
        reset_state = json.loads(body)["state"]
        check(reset_state["scene_id"] == old_scene + 1,
              f"reset 后 scene_id 应为 {old_scene + 1}")
        check(reset_state["robot"] == [1, 1], "reset 后 robot 未回到 [1,1]")
        check(reset_state["steps"] == 0, "reset 后 steps 未归零")
        check(reset_state["mode"] == "idle", "reset 后 mode 不是 idle")

        status, _, body = http(base, "/server.py")
        check(status == 404, f"GET /server.py 应为 404，实际 {status}")
        try:
            payload = json.loads(body)
            check(payload.get("ok") is False, "源码路径错误响应不是 ok=false")
        except json.JSONDecodeError:
            raise AssertionError("源码路径错误响应不是 JSON")

        print(f"SMOKE PASS: {base}（{checks} 项检查）")
        return 0
    except AssertionError as error:
        return fail(str(error))


if __name__ == "__main__":
    raise SystemExit(main())
