"""The node pool: registry + router + task queue + cached connections.

A :class:`NodePool` is the single object the MCP server holds when a node
registry is configured (``--nodes`` / ``FREECAD_MCP_NODES``). Without one the
server keeps its legacy single-connection behaviour. Connections are cached per
node (a :class:`FreeCADConnection` builds a fresh transport per call, so caching
only remembers host/port/token) and verified once on first use.
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

from ..freecad_client import FreeCADConnection
from .registry import DEFAULT_NODES_PATH, NodeRecord, NodeRegistry
from .routing import PoolRouter
from .tasks import TaskQueue

DEFAULT_CONNECTION_TIMEOUT = 150


class NodePool:
    """Bundles the pool pieces and owns per-node connections."""

    def __init__(
        self,
        registry: NodeRegistry,
        restricted_mode: bool = False,
        connection_timeout: float = DEFAULT_CONNECTION_TIMEOUT,
    ) -> None:
        self.registry = registry
        self.restricted_mode = restricted_mode
        self.connection_timeout = connection_timeout
        self.router = PoolRouter(registry)
        self._connections: dict[str, FreeCADConnection] = {}
        self._verified: set[str] = set()
        self._conn_lock = threading.Lock()
        self.tasks = TaskQueue(
            router=self.router,
            connection_factory=self.connection_for,
            max_concurrent=registry.routing.max_concurrent_tasks,
            max_retries=registry.routing.max_retries,
        )

    @classmethod
    def from_path(cls, path: str | Path, restricted_mode: bool = False,
                  connection_timeout: float = DEFAULT_CONNECTION_TIMEOUT) -> "NodePool":
        registry = NodeRegistry(path).load()
        return cls(registry, restricted_mode, connection_timeout)

    # -- connections -------------------------------------------------------
    def connection_for(self, node_name: str) -> FreeCADConnection:
        record = self.registry.get(node_name)
        if record is None:
            raise KeyError(f"node {node_name!r} is not in the registry")
        with self._conn_lock:
            connection = self._connections.get(node_name)
            if connection is None:
                connection = FreeCADConnection(
                    host=record.host, port=record.port, token=record.token,
                    timeout=self.connection_timeout)
                self._connections[node_name] = connection
            connection.restricted_mode = self.restricted_mode
            return connection

    def is_verified(self, node_name: str) -> bool:
        with self._conn_lock:
            return node_name in self._verified

    def mark_verified(self, node_name: str) -> None:
        with self._conn_lock:
            self._verified.add(node_name)

    def invalidate(self, node_name: str) -> None:
        """Forget a node's cached connection/verification (e.g. after restart)."""
        with self._conn_lock:
            self._connections.pop(node_name, None)
            self._verified.discard(node_name)

    def sync_settings(self) -> None:
        self.tasks.max_concurrent = self.registry.routing.max_concurrent_tasks
        self.tasks.max_retries = self.registry.routing.max_retries

    # -- lifecycle ---------------------------------------------------------
    def start(self) -> None:
        self.tasks.start()

    def stop(self) -> None:
        self.tasks.stop()

    def node_names(self) -> list[str]:
        return [record.name for record in self.registry.list()]

    def __bool__(self) -> bool:
        return len(self.registry) > 0