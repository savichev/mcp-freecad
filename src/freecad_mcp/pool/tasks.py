"""Asynchronous task queue spread across the node pool (R6=b).

``submit`` queues a code task; a background dispatcher assigns it to a node
(document affinity first, then capability/load), launches it with the node's
``execute_code_async`` (so the FreeCAD GUI thread is never blocked by the
server), and polls ``get_async_status`` until the job finishes. If the node
dies or the launch fails, the task fails over to another healthy node up to
``max_retries`` times; otherwise it is marked failed.

The dispatcher is non-blocking: many tasks can be in flight at once, bounded by
``max_concurrent_tasks``. Each in-flight task holds one unit of router load, so
capability routing naturally steers new work away from busy nodes.
"""

from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable

from .routing import PoolRouter, RoutingError

#: Generic task class for pool tasks that do not name a benchmark family.
DEFAULT_TASK_CLASS = "execute_code"

DEFAULT_TASK_TIMEOUT = 1800.0
DEFAULT_POLL_INTERVAL = 0.5


class TaskQueueError(RuntimeError):
    """Raised for invalid queue operations (unknown id, queue stopped)."""


@dataclass
class PoolTask:
    """One queued code task and its lifecycle state."""

    id: str
    code: str
    doc_name: str | None
    task_class: str
    timeout: float
    state: str = "pending"  # pending | running | done | failed | cancelled
    node: str | None = None
    job_id: str | None = None
    error: str | None = None
    traceback: str | None = None
    retries: int = 0
    created: float = field(default_factory=time.time)
    updated: float = field(default_factory=time.time)
    started: float | None = None
    finished: float | None = None

    def to_dict(self, include_code: bool = False) -> dict[str, Any]:
        data: dict[str, Any] = {
            "id": self.id,
            "state": self.state,
            "node": self.node,
            "job_id": self.job_id,
            "task_class": self.task_class,
            "doc_name": self.doc_name,
            "retries": self.retries,
            "created": self.created,
            "updated": self.updated,
            "started": self.started,
            "finished": self.finished,
        }
        if self.error:
            data["error"] = self.error
        if self.traceback:
            data["traceback"] = self.traceback
        if include_code:
            data["code"] = self.code
        return data


class TaskQueue:
    """Background-dispatched code tasks across pool nodes."""

    def __init__(
        self,
        router: PoolRouter,
        connection_factory: Callable[[str], Any],
        max_concurrent: int = 4,
        max_retries: int = 2,
        poll_interval: float = DEFAULT_POLL_INTERVAL,
        default_timeout: float = DEFAULT_TASK_TIMEOUT,
    ) -> None:
        self._lock = threading.RLock()
        self.router = router
        self._connection_factory = connection_factory
        self.max_concurrent = max_concurrent
        self.max_retries = max_retries
        self.poll_interval = poll_interval
        self.default_timeout = default_timeout
        self._tasks: dict[str, PoolTask] = {}
        self._order: list[str] = []
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # -- public API --------------------------------------------------------
    def submit(self, code: str, doc_name: str | None = None,
               task_class: str = DEFAULT_TASK_CLASS,
               timeout: float | None = None) -> str:
        if not isinstance(code, str) or not code.strip():
            raise TaskQueueError("task code must be a non-empty string")
        task = PoolTask(
            id=f"pooltask-{uuid.uuid4().hex}",
            code=code,
            doc_name=doc_name,
            task_class=task_class or DEFAULT_TASK_CLASS,
            timeout=float(timeout) if timeout else self.default_timeout,
        )
        with self._lock:
            self._tasks[task.id] = task
            self._order.append(task.id)
        return task.id

    def status(self, task_id: str, include_code: bool = False) -> dict[str, Any]:
        with self._lock:
            task = self._tasks.get(task_id)
        if task is None:
            raise TaskQueueError(f"unknown task {task_id!r}")
        return task.to_dict(include_code=include_code)

    def list_tasks(self, state: str | None = None,
                   include_code: bool = False) -> list[dict[str, Any]]:
        with self._lock:
            tasks = [self._tasks[tid] for tid in self._order if tid in self._tasks]
        if state:
            tasks = [t for t in tasks if t.state == state]
        return [t.to_dict(include_code=include_code) for t in tasks]

    def cancel(self, task_id: str) -> bool:
        """Best-effort cancel: pending tasks drop, running ones are abandoned.

        A running remote job cannot be stopped from here (the node owns it), so
        cancelling only stops the queue from tracking it.
        """
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                return False
            if task.state in ("pending", "running"):
                task.state = "cancelled"
                task.updated = time.time()
                task.finished = time.time()
                if task.node:
                    self.router.release(task.node)
                return True
            return False

    def start(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, daemon=True,
                                            name="freecad-pool-tasks")
            self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout)
        with self._lock:
            self._thread = None

    @property
    def running(self) -> int:
        with self._lock:
            return sum(1 for t in self._tasks.values() if t.state == "running")

    # -- dispatcher --------------------------------------------------------
    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self._tick()
            except Exception:  # a bad node must never kill the dispatcher
                pass
            self._stop.wait(self.poll_interval)

    def _tick(self) -> None:
        self._dispatch_pending()
        self._poll_running()

    def _dispatch_pending(self) -> None:
        slots = self.max_concurrent - self.running
        if slots <= 0:
            return
        with self._lock:
            pending = [self._tasks[tid] for tid in self._order
                       if (t := self._tasks.get(tid)) is not None and t.state == "pending"]
        # Bounded pass over a snapshot: a task that cannot find a healthy node
        # stays pending and is retried on a later tick, never spun on here.
        for task in pending[:slots]:
            self._launch(task)

    def _launch(self, task: PoolTask) -> None:
        node = self._pick_node(task)
        if node is None:
            return  # nothing healthy; leave pending for the next tick
        try:
            connection = self._connection_factory(node)
            response = connection.execute_code_async(task.code)
        except Exception as exc:
            self._on_node_failure(task, node, f"launch failed on {node}: {exc}")
            return
        if not isinstance(response, dict) or not response.get("success"):
            error = response.get("error") if isinstance(response, dict) else str(response)
            self._on_node_failure(task, node, f"node {node} rejected the task: {error}")
            return
        self.router.mark_up(node)
        self.router.acquire(node)
        with self._lock:
            task.node = node
            task.job_id = response.get("job_id")
            task.state = "running"
            task.started = time.time()
            task.updated = time.time()

    def _pick_node(self, task: PoolTask) -> str | None:
        try:
            return self.router.select(task_class=task.task_class,
                                      doc_name=task.doc_name)
        except RoutingError:
            return None

    def _on_node_failure(self, task: PoolTask, node: str, error: str) -> None:
        self.router.mark_down(node)
        self._failover(task, error)

    def _failover(self, task: PoolTask, error: str,
                  traceback: str | None = None) -> None:
        with self._lock:
            task.retries += 1
            task.error = error
            if traceback:
                task.traceback = traceback
            task.updated = time.time()
            if task.node:
                self.router.release(task.node)
                task.node = None
            if task.retries > self.max_retries:
                task.state = "failed"
                task.finished = time.time()
                return
            task.state = "pending"  # re-queued for another node

    def _poll_running(self) -> None:
        with self._lock:
            running = [t for t in self._tasks.values() if t.state == "running"]
        for task in running:
            self._poll_task(task)

    def _poll_task(self, task: PoolTask) -> None:
        node = task.node
        if node is None:
            return
        if not self.router.is_healthy(node):
            self._failover(task, f"node {node} went down mid-task")
            return
        # A task that outlives its budget is abandoned (the remote job may keep
        # running, but the queue stops tracking it and frees its load unit).
        if task.started and (time.time() - task.started) > task.timeout:
            self._finalize(task, state="failed", node=node,
                           error=f"task timed out after {task.timeout:g}s")
            return
        try:
            connection = self._connection_factory(node)
            response = connection.get_async_status(task.job_id or "")
        except Exception as exc:
            # The node became unreachable: mark it down and fail over.
            self._on_node_failure(task, node, f"status poll failed on {node}: {exc}")
            return
        job = response.get("job") if isinstance(response, dict) else None
        if not isinstance(response, dict) or not response.get("success") or not job:
            # Unknown job (node restarted / history reset) -> node-level problem.
            error = response.get("error") if isinstance(response, dict) else str(response)
            self._on_node_failure(task, node, f"lost job on {node}: {error}")
            return
        state = job.get("state")
        if state == "done":
            self.router.release(node)
            self._finalize(task, state="done", node=node)
        elif state == "failed":
            # The code itself failed on a healthy node; retrying the same code
            # elsewhere would fail identically, so finish without failover.
            self.router.release(node)
            self._finalize(task, state="failed", node=node,
                           error=job.get("error") or "remote job failed",
                           traceback=job.get("traceback"))
        # else: still running -> check again next tick

    def _finalize(self, task: PoolTask, state: str, node: str,
                  error: str | None = None, traceback: str | None = None) -> None:
        with self._lock:
            task.state = state
            task.node = node
            task.error = error
            if traceback:
                task.traceback = traceback
            task.finished = time.time()
            task.updated = time.time()