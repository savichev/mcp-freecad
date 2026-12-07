"""Routing decisions for the FreeCAD node pool (R4=a).

The router answers two questions:

* Which node owns a document? ``create_document`` records an affinity, and every
  later call that names the document is sent to its owner (document affinity).
* Which node should run a new, document-less piece of work? Among healthy
  nodes the router picks by capability: each node carries a benchmark profile
  (per-task-class cost, lower is faster), combined with its manual ``weight``
  and current load. Nodes without a profile fall back to a neutral cost.

Health is explicit: a node is marked down when a call to it fails, and comes
back up when it answers again. A document whose owner is down is not silently
moved -- the caller decides whether to reopen it from its saved file.
"""

from __future__ import annotations

import threading
from collections import defaultdict
from typing import Any

from .benchmark import DEFAULT_COST, BenchmarkProfile
from .registry import NodeRecord, NodeRegistry


class RoutingError(RuntimeError):
    """Raised when no node can be selected (pool empty or everything down)."""


class PoolRouter:
    """Affinity + capability routing over a :class:`NodeRegistry`."""

    def __init__(self, registry: NodeRegistry, policy: str | None = None) -> None:
        self._lock = threading.RLock()
        self.registry = registry
        self._policy_override = policy
        self._affinity: dict[str, str] = {}
        self._load: dict[str, int] = defaultdict(int)
        self._down: set[str] = set()
        self._rr_cursor = 0

    # -- policy ------------------------------------------------------------
    @property
    def policy(self) -> str:
        return self._policy_override or self.registry.routing.default_policy

    # -- health ------------------------------------------------------------
    def mark_down(self, name: str) -> None:
        with self._lock:
            self._down.add(name)

    def mark_up(self, name: str) -> None:
        with self._lock:
            self._down.discard(name)

    def is_down(self, name: str) -> bool:
        with self._lock:
            return name in self._down

    def is_healthy(self, name: str) -> bool:
        record = self.registry.get(name)
        with self._lock:
            return (record is not None and record.enabled
                    and name not in self._down)

    def healthy_nodes(self) -> list[NodeRecord]:
        with self._lock:
            return [record for record in self.registry.enabled()
                    if record.name not in self._down]

    # -- cost / scoring ----------------------------------------------------
    @staticmethod
    def _cost_for(record: NodeRecord, task_class: str | None) -> float:
        profile = record.benchmark
        if task_class and isinstance(profile, dict):
            try:
                return BenchmarkProfile.from_dict(profile).cost(task_class)
            except Exception:
                pass
        return DEFAULT_COST

    def _score(self, record: NodeRecord, task_class: str | None) -> float:
        with self._lock:
            load = self._load.get(record.name, 0)
        cost = self._cost_for(record, task_class)
        # Higher is better: heavier manual weight, faster benchmark, less load.
        return float(record.weight) / cost / (1.0 + load)

    # -- document affinity -------------------------------------------------
    def resolve_document(self, doc_name: str) -> str | None:
        """Owner of ``doc_name`` if it still exists and is healthy."""
        with self._lock:
            owner = self._affinity.get(doc_name)
        if owner is None:
            return None
        return owner if self.is_healthy(owner) else None

    def owner_record(self, doc_name: str) -> NodeRecord | None:
        owner = self.resolve_document(doc_name)
        return self.registry.get(owner) if owner else None

    def assign_document(self, doc_name: str, task_class: str | None = None,
                        node: str | None = None) -> str:
        """Pick a node for a new document and record the affinity."""
        name = node or self.select(task_class=task_class)
        with self._lock:
            self._affinity[doc_name] = name
        return name

    def set_affinity(self, doc_name: str, node: str) -> None:
        with self._lock:
            self._affinity[doc_name] = node

    def release_document(self, doc_name: str) -> None:
        with self._lock:
            self._affinity.pop(doc_name, None)

    def documents_of(self, node: str) -> list[str]:
        with self._lock:
            return [doc for doc, owner in self._affinity.items() if owner == node]

    def drop_node(self, node: str) -> list[str]:
        """Forget affinity for a removed/down node; return its documents."""
        docs = self.documents_of(node)
        with self._lock:
            for doc in docs:
                self._affinity.pop(doc, None)
        return docs

    # -- load tracking -----------------------------------------------------
    def acquire(self, name: str) -> None:
        with self._lock:
            self._load[name] += 1

    def release(self, name: str) -> None:
        with self._lock:
            current = self._load.get(name, 0)
            self._load[name] = max(0, current - 1)

    def load_of(self, name: str) -> int:
        with self._lock:
            return self._load.get(name, 0)

    # -- selection ---------------------------------------------------------
    def select(self, task_class: str | None = None, doc_name: str | None = None) -> str:
        """Choose a node for work, honouring document affinity first."""
        if doc_name is not None:
            owner = self.resolve_document(doc_name)
            if owner is not None:
                return owner
        candidates = self.healthy_nodes()
        if not candidates:
            raise RoutingError(
                "no healthy nodes available in the pool; check 'pool_status' "
                "and node health")
        policy = self.policy
        if policy == "round_robin":
            return self._round_robin(candidates)
        if policy == "least_load":
            return min(candidates, key=lambda r: (self.load_of(r.name), r.name)).name
        # capability (default): best score, deterministic tie-break by name.
        return max(candidates, key=lambda r: (self._score(r, task_class),
                                              tuple(-ord(c) for c in r.name))).name

    def _round_robin(self, candidates: list[NodeRecord]) -> str:
        ordered = sorted(candidates, key=lambda r: r.name)
        with self._lock:
            index = self._rr_cursor % len(ordered)
            self._rr_cursor += 1
        return ordered[index].name