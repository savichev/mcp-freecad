"""Unit tests for pool routing (affinity, capability, load, policies)."""

import pytest

from freecad_mcp.pool.registry import NodeRecord, NodeRegistry
from freecad_mcp.pool.routing import PoolRouter, RoutingError


def _registry(*names, **per_node):
    registry = NodeRegistry()
    for name in names:
        registry.add(NodeRecord(name=name, **per_node.get(name, {})))
    return registry


def _router(*names, **per_node):
    registry = _registry(*names, **per_node)
    return PoolRouter(registry)


class TestDocumentAffinity:
    def test_assign_and_resolve(self):
        router = _router("a", "b")
        router.assign_document("doc1", node="a")
        assert router.resolve_document("doc1") == "a"
        assert router.documents_of("a") == ["doc1"]

    def test_resolve_unknown_document(self):
        router = _router("a")
        assert router.resolve_document("ghost") is None

    def test_release(self):
        router = _router("a")
        router.assign_document("doc1", node="a")
        router.release_document("doc1")
        assert router.resolve_document("doc1") is None
        assert router.documents_of("a") == []

    def test_down_owner_is_not_resolved(self):
        router = _router("a", "b")
        router.assign_document("doc1", node="a")
        router.mark_down("a")
        assert router.resolve_document("doc1") is None

    def test_drop_node_releases_affinity(self):
        router = _router("a", "b")
        router.assign_document("doc1", node="a")
        router.assign_document("doc2", node="a")
        dropped = router.drop_node("a")
        assert sorted(dropped) == ["doc1", "doc2"]
        assert router.resolve_document("doc1") is None

    def test_assign_document_selects_when_no_node(self):
        router = _router("a")
        chosen = router.assign_document("doc1")
        assert chosen == "a"
        assert router.resolve_document("doc1") == "a"


class TestHealth:
    def test_healthy_by_default(self):
        router = _router("a", "b")
        assert router.is_healthy("a")
        assert [r.name for r in router.healthy_nodes()] == ["a", "b"]

    def test_mark_down_and_up(self):
        router = _router("a")
        router.mark_down("a")
        assert not router.is_healthy("a")
        assert router.healthy_nodes() == []
        router.mark_up("a")
        assert router.is_healthy("a")

    def test_disabled_node_is_unhealthy(self):
        router = _registry("a")
        router.get("a").enabled = False
        rt = PoolRouter(router)
        assert not rt.is_healthy("a")


class TestCapabilityRouting:
    def test_fastest_node_wins_for_class(self):
        router = _router("slow", "fast")
        router.registry.get("slow").benchmark = {"costs": {"booleans": 1.0}}
        router.registry.get("fast").benchmark = {"costs": {"booleans": 0.1}}
        assert router.select(task_class="booleans") == "fast"

    def test_class_isolation(self):
        # "fast" is fast at booleans but slow at techdraw; each class picks
        # the node that benchmarks best for it.
        router = _router("a", "b")
        router.registry.get("a").benchmark = {"costs": {"booleans": 0.1, "techdraw": 2.0}}
        router.registry.get("b").benchmark = {"costs": {"booleans": 2.0, "techdraw": 0.1}}
        assert router.select(task_class="booleans") == "a"
        assert router.select(task_class="techdraw") == "b"

    def test_weight_breaks_cost_tie(self):
        router = _router("low", "high")
        router.registry.get("low").benchmark = {"costs": {"booleans": 0.5}}
        router.registry.get("high").benchmark = {"costs": {"booleans": 0.5}}
        router.registry.get("high").weight = 10.0
        assert router.select(task_class="booleans") == "high"

    def test_load_shifts_selection(self):
        router = _router("a", "b")
        router.registry.get("a").benchmark = {"costs": {"booleans": 0.2}}
        router.registry.get("b").benchmark = {"costs": {"booleans": 0.5}}
        # a is faster, but load it enough that b becomes the better pick.
        for _ in range(5):
            router.acquire("a")
        assert router.load_of("a") == 5
        assert router.select(task_class="booleans") == "b"

    def test_no_benchmark_uses_neutral_cost(self):
        router = _router("a", "b")  # neither has a benchmark
        chosen = router.select(task_class="booleans")
        assert chosen in ("a", "b")


class TestPolicies:
    def test_round_robin_cycles(self):
        router = _router("a", "b", "c")
        router._policy_override = "round_robin"
        picks = [router.select() for _ in range(6)]
        assert picks == ["a", "b", "c", "a", "b", "c"]

    def test_least_load(self):
        router = _router("a", "b")
        router._policy_override = "least_load"
        router.acquire("a")
        assert router.select() == "b"
        router.release("b")
        assert router.select() == "b"  # b still least loaded (0 vs 1)

    def test_capability_is_default(self):
        router = _router("a")
        assert router.policy == "capability"

    def test_explicit_policy_override(self):
        router = _router("a")
        router._policy_override = "least_load"
        assert router.policy == "least_load"


class TestSelectionFailures:
    def test_empty_pool_raises(self):
        router = PoolRouter(NodeRegistry())
        with pytest.raises(RoutingError):
            router.select()

    def test_all_down_raises(self):
        router = _router("a", "b")
        router.mark_down("a")
        router.mark_down("b")
        with pytest.raises(RoutingError):
            router.select()

    def test_doc_with_down_owner_and_no_alternative_raises(self):
        router = _router("a")
        router.assign_document("doc1", node="a")
        router.mark_down("a")
        # resolve_document returns None, then select() finds nothing healthy.
        assert router.resolve_document("doc1") is None
        with pytest.raises(RoutingError):
            router.select(doc_name="doc1")