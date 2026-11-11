"""Transport preconditions for existing business-focused HTTP tests.

These tests deliberately use a current single-client version; adversarial stale,
missing and multi-client cases use real GET snapshots in test_control_guards.py.
"""

def guard_headers(server, client="business-tests"):
    with server.world._lock:
        return {"X-Aurora-Instance": server.instance_id,
                "X-Aurora-Scene": str(server.world.scene_id),
                "X-Aurora-Revision": str(server.revision),
                "X-Aurora-Client": client}


def business_state(state):
    return {key: value for key, value in state.items() if key != "control"}
