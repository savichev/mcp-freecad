"""Unit tests for the pool task queue (stub connections, no threads, no FreeCAD)."""

import pytest

from freecad_mcp.pool.registry import NodeRecord, NodeRegistry
from freecad_mcp.pool.routing import PoolRouter
from freecad_mcp.pool.tasks import TaskQueue, TaskQueueError


class StubConnection:
    """Fake node connection: records launches/polls, replays scripted job states."""

    def __init__(self, name, launch_error=None, job_states=None,
                 job_error=None, poll_error=False):
        self.name = name
        self.launch_error = launch_error
        self.job_states = list(job_states or ["done"])
        self.job_error = job_error
        self.poll_error = poll_error
        self.launched = []
        self.poll_count = 0

    def execute_code_async(self, code):
        self.launched.append(code)
        if self.launch_error:
            raise self.launch_error
        return {"success": True, "job_id": f"job-{self.name}"}

    def get_async_status(self, job_id):
        if self.poll_error:
            raise RuntimeError("connection refused")
        self.poll_count += 1
        state = self.job_states[min(self.poll_count - 1, len(self.job_states) - 1)]
        if state == "done":
            return {"success": True, "job": {"state": "done"}}
        if state == "failed":
            return {"success": True,
                    "job": {"state": "failed", "error": self.job_error or "boom"}}
        return {"success": True, "job": {"state": "running"}}


def _make_queue(node_names=("a", "b"), max_retries=2, max_concurrent=4):
    registry = NodeRegistry()
    for name in node_names:
        registry.add(NodeRecord(name=name))
    router = PoolRouter(registry)
    connections = {name: StubConnection(name) for name in node_names}
    queue = TaskQueue(router, connection_factory=lambda n: connections[n],
                      max_concurrent=max_concurrent, max_retries=max_retries,
                      poll_interval=0)
    return queue, router, connections


class TestSubmit:
    def test_submit_is_pending(self):
        queue, _router, _conns = _make_queue()
        task_id = queue.submit("print(1)")
        status = queue.status(task_id)
        assert status["state"] == "pending"
        assert status["node"] is None
        assert status["task_class"] == "execute_code"

    def test_submit_rejects_empty_code(self):
        queue, _router, _conns = _make_queue()
        with pytest.raises(TaskQueueError):
            queue.submit("   ")

    def test_status_unknown_raises(self):
        queue, _router, _conns = _make_queue()
        with pytest.raises(TaskQueueError):
            queue.status("nope")

    def test_list_and_filter(self):
        queue, _router, _conns = _make_queue()
        queue.submit("a")
        queue.submit("b")
        assert len(queue.list_tasks()) == 2
        queue._dispatch_pending()
        running = queue.list_tasks(state="running")
        assert len(running) >= 1


class TestDispatchAndCompletion:
    def test_launch_then_done(self):
        queue, router, conns = _make_queue()
        task_id = queue.submit("code")
        queue._dispatch_pending()
        status = queue.status(task_id)
        assert status["state"] == "running"
        assert status["node"] in ("a", "b")
        assert status["job_id"]
        queue._poll_running()
        assert queue.status(task_id)["state"] == "done"

    def test_running_then_done(self):
        queue, _router, conns = _make_queue()
        for conn in conns.values():
            conn.job_states = ["running", "running", "done"]
        task_id = queue.submit("code")
        queue._dispatch_pending()
        assert queue.status(task_id)["state"] == "running"
        queue._poll_running()  # still running
        assert queue.status(task_id)["state"] == "running"
        queue._poll_running()  # still running
        assert queue.status(task_id)["state"] == "running"
        queue._poll_running()  # done
        assert queue.status(task_id)["state"] == "done"

    def test_load_tracked_during_flight(self):
        queue, router, _conns = _make_queue()
        task_id = queue.submit("code")
        queue._dispatch_pending()
        node = queue.status(task_id)["node"]
        assert router.load_of(node) == 1
        queue._poll_running()
        assert router.load_of(node) == 0

    def test_max_concurrent_respected(self):
        queue, _router, conns = _make_queue(max_concurrent=1)
        for conn in conns.values():
            conn.job_states = ["running"]
        t1 = queue.submit("one")
        t2 = queue.submit("two")
        queue._dispatch_pending()  # only one slot; first submitted wins
        assert len(queue.list_tasks(state="running")) == 1
        assert queue.status(t1)["state"] == "running"
        assert queue.status(t2)["state"] == "pending"


class TestFailover:
    def test_launch_failure_fails_over(self):
        queue, router, conns = _make_queue()
        conns["a"].launch_error = RuntimeError("down")
        task_id = queue.submit("code")
        queue._dispatch_pending()  # a fails -> down, task re-queued
        status = queue.status(task_id)
        assert status["state"] == "pending"
        assert status["retries"] == 1
        assert router.is_down("a")
        queue._dispatch_pending()  # b is the only healthy node
        status = queue.status(task_id)
        assert status["state"] == "running" and status["node"] == "b"
        queue._poll_running()
        assert queue.status(task_id)["state"] == "done"

    def test_poll_connection_error_fails_over(self):
        queue, router, conns = _make_queue()
        conns["a"].poll_error = True
        task_id = queue.submit("code")
        queue._dispatch_pending()  # launch ok on a
        queue._poll_running()      # poll error -> a down, failover
        status = queue.status(task_id)
        assert status["state"] == "pending" and status["retries"] == 1
        assert router.is_down("a")
        queue._dispatch_pending()  # b
        queue._poll_running()      # b done
        assert queue.status(task_id)["state"] == "done"

    def test_code_failure_does_not_retry(self):
        queue, router, conns = _make_queue()
        for conn in conns.values():
            conn.job_states = ["failed"]
            conn.job_error = "ValueError: bad"
        task_id = queue.submit("code")
        queue._dispatch_pending()
        queue._poll_running()
        status = queue.status(task_id)
        assert status["state"] == "failed"
        assert status["retries"] == 0  # code errors are not retried
        assert "ValueError" in (status.get("error") or "")
        # The node itself stays healthy: the code failed, not the node.
        assert any(router.is_healthy(n) for n in ("a", "b"))

    def test_all_nodes_down_fails_after_retries(self):
        queue, _router, conns = _make_queue(max_retries=1)
        conns["a"].launch_error = RuntimeError("down")
        conns["b"].launch_error = RuntimeError("down")
        task_id = queue.submit("code")
        queue._dispatch_pending()  # a fails -> pending (retries=1)
        queue._dispatch_pending()  # b fails -> retries=2 > 1 -> failed
        status = queue.status(task_id)
        assert status["state"] == "failed"
        assert status["retries"] == 2


class TestCancel:
    def test_cancel_pending(self):
        queue, _router, _conns = _make_queue()
        task_id = queue.submit("code")
        assert queue.cancel(task_id) is True
        assert queue.status(task_id)["state"] == "cancelled"
        queue._dispatch_pending()  # cancelled tasks are not dispatched
        assert queue.status(task_id)["state"] == "cancelled"

    def test_cancel_unknown(self):
        queue, _router, _conns = _make_queue()
        assert queue.cancel("nope") is False

    def test_cancel_done_is_noop(self):
        queue, _router, _conns = _make_queue()
        task_id = queue.submit("code")
        queue._dispatch_pending()
        queue._poll_running()
        assert queue.cancel(task_id) is False