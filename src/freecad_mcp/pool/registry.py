"""Node registry for the FreeCAD MCP server pool.

A node is one FreeCAD instance reachable over RPC (its own host:port, plus an
optional auth token). Nodes are described in a JSON registry file so they can
be managed by hand and augmented with benchmark profiles. The registry is
thread-safe because the MCP server serves tools from worker threads.

Schema (version 1)::

    {
      "version": 1,
      "nodes": [
        {"name": "ws01", "host": "localhost", "port": 9875, "token": null,
         "labels": ["gui"], "weight": 1.0, "enabled": true, "benchmark": null}
      ],
      "routing": {"default_policy": "capability", "max_retries": 2,
                   "max_concurrent_tasks": 4}
    }
"""

from __future__ import annotations

import json
import os
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

#: Default location of the registry file (P1=a), overridable per server.
DEFAULT_NODES_PATH = Path.home() / ".config" / "freecad-mcp" / "nodes.json"

#: Node names double as routing keys, so they stay URL/JSON friendly.
_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,63}$")

_REGISTRY_VERSION = 1


class RegistryError(ValueError):
    """Raised when the registry file or a node entry is invalid."""


@dataclass
class NodeRecord:
    """One FreeCAD node in the pool."""

    name: str
    host: str = "localhost"
    port: int = 9875
    token: str | None = None
    labels: list[str] = field(default_factory=list)
    weight: float = 1.0
    enabled: bool = True
    benchmark: dict[str, Any] | None = None

    def validate(self) -> None:
        if not isinstance(self.name, str) or not _NAME_RE.match(self.name):
            raise RegistryError(
                f"node name {self.name!r} must match {_NAME_RE.pattern}")
        if not isinstance(self.host, str) or not self.host.strip():
            raise RegistryError(f"node {self.name!r}: host must be a non-empty string")
        if not isinstance(self.port, int) or isinstance(self.port, bool) \
                or not 1 <= self.port <= 65535:
            raise RegistryError(f"node {self.name!r}: port must be 1..65535")
        if self.token is not None and not isinstance(self.token, str):
            raise RegistryError(f"node {self.name!r}: token must be a string or null")
        if not isinstance(self.labels, list) or not all(
                isinstance(label, str) for label in self.labels):
            raise RegistryError(f"node {self.name!r}: labels must be a list of strings")
        if not isinstance(self.weight, (int, float)) or isinstance(self.weight, bool) \
                or not self.weight > 0:
            raise RegistryError(f"node {self.name!r}: weight must be a positive number")
        if not isinstance(self.enabled, bool):
            raise RegistryError(f"node {self.name!r}: enabled must be a boolean")
        if self.benchmark is not None and not isinstance(self.benchmark, dict):
            raise RegistryError(f"node {self.name!r}: benchmark must be an object or null")

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "host": self.host,
            "port": self.port,
            "token": self.token,
            "labels": list(self.labels),
            "weight": float(self.weight),
            "enabled": bool(self.enabled),
            "benchmark": self.benchmark,
        }

    @classmethod
    def from_dict(cls, data: Any) -> "NodeRecord":
        if not isinstance(data, dict):
            raise RegistryError(f"node entry must be an object, got {type(data).__name__}")
        name = data.get("name")
        record = cls(
            name=name,
            host=data.get("host", "localhost"),
            port=data.get("port", 9875),
            token=data.get("token"),
            labels=list(data.get("labels", [])),
            weight=data.get("weight", 1.0),
            enabled=bool(data.get("enabled", True)),
            benchmark=data.get("benchmark"),
        )
        record.validate()
        return record


@dataclass
class RoutingConfig:
    """Pool-wide routing and task settings (R4/R6)."""

    default_policy: str = "capability"  # capability | round_robin | least_load
    max_retries: int = 2
    max_concurrent_tasks: int = 4

    def validate(self) -> None:
        if self.default_policy not in ("capability", "round_robin", "least_load"):
            raise RegistryError(
                f"routing.default_policy must be capability/round_robin/least_load, "
                f"got {self.default_policy!r}")
        if not isinstance(self.max_retries, int) or not 0 <= self.max_retries <= 10:
            raise RegistryError("routing.max_retries must be 0..10")
        if not isinstance(self.max_concurrent_tasks, int) or not 1 <= self.max_concurrent_tasks <= 64:
            raise RegistryError("routing.max_concurrent_tasks must be 1..64")


class NodeRegistry:
    """Thread-safe collection of nodes loaded from a JSON file."""

    def __init__(self, path: str | os.PathLike | None = None) -> None:
        self._lock = threading.RLock()
        self.path = Path(path) if path else DEFAULT_NODES_PATH
        self._nodes: dict[str, NodeRecord] = {}
        self.routing = RoutingConfig()

    # -- persistence -------------------------------------------------------
    def load(self, path: str | os.PathLike | None = None) -> "NodeRegistry":
        """Load the registry file; a missing file yields an empty pool."""
        if path is not None:
            self.path = Path(path)
        with self._lock:
            self._nodes.clear()
            self.routing = RoutingConfig()
            if not self.path.exists():
                return self
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise RegistryError(f"cannot read registry {self.path}: {exc}") from exc
            if not isinstance(data, dict):
                raise RegistryError(f"registry root must be an object, got {type(data).__name__}")
            version = data.get("version", _REGISTRY_VERSION)
            if version != _REGISTRY_VERSION:
                raise RegistryError(f"unsupported registry version {version!r}")
            routing = data.get("routing", {})
            if routing:
                self.routing = RoutingConfig(
                    default_policy=routing.get("default_policy", "capability"),
                    max_retries=routing.get("max_retries", 2),
                    max_concurrent_tasks=routing.get("max_concurrent_tasks", 4),
                )
                self.routing.validate()
            for entry in data.get("nodes", []):
                record = NodeRecord.from_dict(entry)
                if record.name in self._nodes:
                    raise RegistryError(f"duplicate node name {record.name!r}")
                self._nodes[record.name] = record
            return self

    def save(self, path: str | os.PathLike | None = None) -> Path:
        """Write the registry file (atomic replace), creating its directory."""
        if path is not None:
            self.path = Path(path)
        with self._lock:
            payload = {
                "version": _REGISTRY_VERSION,
                "nodes": [record.to_dict() for record in self._nodes.values()],
                "routing": {
                    "default_policy": self.routing.default_policy,
                    "max_retries": self.routing.max_retries,
                    "max_concurrent_tasks": self.routing.max_concurrent_tasks,
                },
            }
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                           encoding="utf-8")
            os.replace(tmp, self.path)
            return self.path

    # -- mutation ----------------------------------------------------------
    def add(self, record: NodeRecord, replace: bool = False) -> NodeRecord:
        record.validate()
        with self._lock:
            if record.name in self._nodes and not replace:
                raise RegistryError(f"node {record.name!r} already exists")
            self._nodes[record.name] = record
            return record

    def remove(self, name: str) -> NodeRecord:
        with self._lock:
            try:
                return self._nodes.pop(name)
            except KeyError:
                raise RegistryError(f"node {name!r} not found") from None

    def set_benchmark(self, name: str, profile: dict[str, Any]) -> NodeRecord:
        with self._lock:
            record = self._nodes.get(name)
            if record is None:
                raise RegistryError(f"node {name!r} not found")
            record.benchmark = profile
            return record

    # -- access ------------------------------------------------------------
    def get(self, name: str) -> NodeRecord | None:
        with self._lock:
            return self._nodes.get(name)

    def list(self) -> list[NodeRecord]:
        with self._lock:
            return list(self._nodes.values())

    def enabled(self) -> list[NodeRecord]:
        with self._lock:
            return [record for record in self._nodes.values() if record.enabled]

    def __len__(self) -> int:
        with self._lock:
            return len(self._nodes)

    def __contains__(self, name: object) -> bool:
        with self._lock:
            return name in self._nodes