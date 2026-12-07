"""Unit tests for the node-pool registry (no FreeCAD required)."""

import json

import pytest

from freecad_mcp.pool.registry import (
    NodeRecord,
    NodeRegistry,
    RegistryError,
    RoutingConfig,
)


def _record(name="n1", **kwargs):
    return NodeRecord(name=name, **kwargs)


class TestNodeRecordValidation:
    def test_defaults_are_valid(self):
        _record().validate()

    @pytest.mark.parametrize("name", ["", "1bad", "has space", "bad!", "-lead", "x" * 65])
    def test_rejects_bad_names(self, name):
        with pytest.raises(RegistryError):
            _record(name).validate()

    @pytest.mark.parametrize("name", ["ok", "node-1", "N_2", "A"])
    def test_accepts_good_names(self, name):
        _record(name).validate()

    @pytest.mark.parametrize("port", [0, -1, 65536, "9875", True])
    def test_rejects_bad_port(self, port):
        with pytest.raises(RegistryError):
            _record(port=port).validate()

    @pytest.mark.parametrize("weight", [0, -1, "1", True, None])
    def test_rejects_bad_weight(self, weight):
        with pytest.raises(RegistryError):
            _record(weight=weight).validate()

    @pytest.mark.parametrize("enabled", ["yes", 1, None])
    def test_rejects_non_bool_enabled(self, enabled):
        with pytest.raises(RegistryError):
            _record(enabled=enabled).validate()

    @pytest.mark.parametrize("benchmark", ["str", 5, []])
    def test_rejects_bad_benchmark(self, benchmark):
        with pytest.raises(RegistryError):
            _record(benchmark=benchmark).validate()

    def test_rejects_blank_host(self):
        with pytest.raises(RegistryError):
            _record(host="  ").validate()

    def test_rejects_non_string_token(self):
        with pytest.raises(RegistryError):
            _record(token=123).validate()

    def test_rejects_non_list_labels(self):
        with pytest.raises(RegistryError):
            _record(labels="gui").validate()


class TestNodeRecordSerialization:
    def test_round_trip(self):
        record = _record("ws01", host="10.0.0.5", port=9876, token="t",
                         labels=["gui", "fast"], weight=2.5, benchmark={"costs": {"booleans": 0.3}})
        restored = NodeRecord.from_dict(record.to_dict())
        assert restored == record

    def test_from_dict_rejects_non_dict(self):
        with pytest.raises(RegistryError):
            NodeRecord.from_dict(["not", "a", "dict"])

    def test_from_dict_applies_defaults(self):
        record = NodeRecord.from_dict({"name": "n"})
        assert record.host == "localhost"
        assert record.port == 9875
        assert record.weight == 1.0
        assert record.enabled is True


class TestRoutingConfig:
    def test_defaults_valid(self):
        RoutingConfig().validate()

    @pytest.mark.parametrize("policy", ["", "magic", "RoundRobin"])
    def test_rejects_bad_policy(self, policy):
        with pytest.raises(RegistryError):
            RoutingConfig(default_policy=policy).validate()

    @pytest.mark.parametrize("retries", [-1, 11])
    def test_rejects_bad_retries(self, retries):
        with pytest.raises(RegistryError):
            RoutingConfig(max_retries=retries).validate()

    @pytest.mark.parametrize("concurrent", [0, 65])
    def test_rejects_bad_concurrent(self, concurrent):
        with pytest.raises(RegistryError):
            RoutingConfig(max_concurrent_tasks=concurrent).validate()


class TestNodeRegistry:
    def test_add_get_list(self):
        registry = NodeRegistry()
        registry.add(_record("a"))
        registry.add(_record("b"))
        assert {r.name for r in registry.list()} == {"a", "b"}
        assert registry.get("a").name == "a"
        assert registry.get("zz") is None
        assert len(registry) == 2
        assert "a" in registry

    def test_duplicate_add_raises(self):
        registry = NodeRegistry()
        registry.add(_record("a"))
        with pytest.raises(RegistryError):
            registry.add(_record("a"))

    def test_add_replace(self):
        registry = NodeRegistry()
        registry.add(_record("a", weight=1.0))
        registry.add(_record("a", weight=5.0), replace=True)
        assert registry.get("a").weight == 5.0

    def test_remove(self):
        registry = NodeRegistry()
        registry.add(_record("a"))
        removed = registry.remove("a")
        assert removed.name == "a"
        assert registry.get("a") is None

    def test_remove_missing_raises(self):
        with pytest.raises(RegistryError):
            NodeRegistry().remove("nope")

    def test_enabled_filter(self):
        registry = NodeRegistry()
        registry.add(_record("on"))
        registry.add(_record("off", enabled=False))
        assert [r.name for r in registry.enabled()] == ["on"]

    def test_set_benchmark(self):
        registry = NodeRegistry()
        registry.add(_record("a"))
        registry.set_benchmark("a", {"costs": {"booleans": 0.2}})
        assert registry.get("a").benchmark == {"costs": {"booleans": 0.2}}

    def test_set_benchmark_missing_raises(self):
        with pytest.raises(RegistryError):
            NodeRegistry().set_benchmark("ghost", {"costs": {}})

    def test_load_missing_file_is_empty(self, tmp_path):
        registry = NodeRegistry(tmp_path / "absent.json")
        registry.load()
        assert len(registry) == 0

    def test_save_then_load_round_trip(self, tmp_path):
        path = tmp_path / "nodes.json"
        registry = NodeRegistry(path)
        registry.add(_record("ws01", host="h", port=1234, token="tok",
                             labels=["gui"], weight=3.0,
                             benchmark={"costs": {"booleans": 0.4}}))
        registry.routing = RoutingConfig(default_policy="least_load", max_retries=5)
        registry.save()

        reloaded = NodeRegistry(path).load()
        assert [r.name for r in reloaded.list()] == ["ws01"]
        record = reloaded.get("ws01")
        assert record.host == "h" and record.port == 1234 and record.token == "tok"
        assert record.weight == 3.0 and record.benchmark == {"costs": {"booleans": 0.4}}
        assert reloaded.routing.default_policy == "least_load"
        assert reloaded.routing.max_retries == 5

    def test_load_rejects_bad_version(self, tmp_path):
        path = tmp_path / "nodes.json"
        path.write_text(json.dumps({"version": 999, "nodes": []}), encoding="utf-8")
        with pytest.raises(RegistryError):
            NodeRegistry(path).load()

    def test_load_rejects_duplicate_names(self, tmp_path):
        path = tmp_path / "nodes.json"
        path.write_text(json.dumps({"version": 1, "nodes": [
            {"name": "dup"}, {"name": "dup"}]}), encoding="utf-8")
        with pytest.raises(RegistryError):
            NodeRegistry(path).load()

    def test_load_rejects_bad_routing(self, tmp_path):
        path = tmp_path / "nodes.json"
        path.write_text(json.dumps({"version": 1, "nodes": [],
                                    "routing": {"default_policy": "bogus"}}),
                        encoding="utf-8")
        with pytest.raises(RegistryError):
            NodeRegistry(path).load()

    def test_save_creates_parent_dir(self, tmp_path):
        path = tmp_path / "nested" / "dir" / "nodes.json"
        registry = NodeRegistry(path)
        registry.add(_record("a"))
        registry.save()
        assert path.exists()

    def test_load_rejects_non_object_root(self, tmp_path):
        path = tmp_path / "nodes.json"
        path.write_text(json.dumps([1, 2, 3]), encoding="utf-8")
        with pytest.raises(RegistryError):
            NodeRegistry(path).load()