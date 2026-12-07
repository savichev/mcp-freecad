"""Server-level tests for the node-pool MCP tools and routing integration.

Connections are faked at the ``NodePool.connection_for`` boundary, so no RPC and
no real registry file are touched (the registry lives in ``tmp_path``).
"""

import json

import pytest
from mcp.types import CallToolResult

from freecad_mcp import server
from freecad_mcp.pool import NodePool, NodeRecord, NodeRegistry
from freecad_mcp.server_state import ServerState


class FakeConnection:
    def __init__(self, name):
        self.name = name
        self.restricted_mode = False
        self.verified = False

    def ping(self):
        return True

    def check_addon_version(self):
        return None

    def create_document(self, name):
        return {"success": True, "document_name": name}

    def disconnect(self):
        pass


def _text(result):
    if isinstance(result, CallToolResult):
        return result.content[0].text
    return result[0].text


def _json(result):
    return json.loads(_text(result))


@pytest.fixture
def pool_server(monkeypatch, tmp_path):
    registry = NodeRegistry(tmp_path / "nodes.json")
    registry.add(NodeRecord(name="a"))
    registry.add(NodeRecord(name="b"))
    pool = NodePool(registry)
    fakes = {name: FakeConnection(name) for name in ("a", "b")}
    monkeypatch.setattr(pool, "connection_for", lambda name: fakes[name])
    state = ServerState()
    state.pool = pool
    monkeypatch.setattr(server, "state", state)
    return pool, fakes, state


@pytest.fixture
def no_pool(monkeypatch):
    state = ServerState()  # pool is None
    monkeypatch.setattr(server, "state", state)
    return state


class TestPoolNotConfigured:
    @pytest.mark.parametrize("call", [
        lambda: server.list_nodes(None),
        lambda: server.pool_status(None),
        lambda: server.add_node(None, name="x", check=False),
        lambda: server.remove_node(None, name="a"),
        lambda: server.benchmark_node(None, name="a", profile={"results": {}}),
        lambda: server.submit_pool_task(None, code="x"),
        lambda: server.get_pool_task_status(None),
    ])
    def test_tools_report_unconfigured_pool(self, no_pool, call):
        result = call()
        assert isinstance(result, CallToolResult)
        assert result.model_dump(by_alias=True)["isError"]
        assert "node pool is not configured" in _text(result)


class TestListAndStatus:
    def test_list_nodes(self, pool_server):
        data = _json(server.list_nodes(None))
        assert data["node_count"] == 2
        assert {node["name"] for node in data["nodes"]} == {"a", "b"}
        assert data["policy"] == "capability"
        assert data["healthy_count"] == 2

    def test_pool_status(self, pool_server):
        data = _json(server.pool_status(None))
        assert data["node_count"] == 2
        assert sorted(data["healthy_nodes"]) == ["a", "b"]
        assert data["tasks"]["total"] == 0


class TestNodeManagement:
    def test_add_node_without_check(self, pool_server):
        pool, _fakes, _state = pool_server
        result = server.add_node(None, name="c", host="10.0.0.9", port=9999,
                                 labels=["gpu"], weight=2.0, check=False)
        data = _json(result)
        assert data["added"] == "c"
        assert data["reachable"] is None  # not checked
        record = pool.registry.get("c")
        assert record.host == "10.0.0.9" and record.port == 9999
        assert record.labels == ["gpu"] and record.weight == 2.0

    def test_add_duplicate_fails(self, pool_server):
        result = server.add_node(None, name="a", check=False)
        assert isinstance(result, CallToolResult)
        assert result.model_dump(by_alias=True)["isError"]

    def test_add_node_invalid_name_fails(self, pool_server):
        result = server.add_node(None, name="bad name", check=False)
        assert isinstance(result, CallToolResult)
        assert result.model_dump(by_alias=True)["isError"]

    def test_remove_node(self, pool_server):
        pool, _fakes, _state = pool_server
        pool.router.assign_document("DocX", node="a")
        data = _json(server.remove_node(None, name="a"))
        assert data["removed"] == "a"
        assert sorted(data["released_documents"]) == ["DocX"]
        assert pool.registry.get("a") is None
        assert pool.router.resolve_document("DocX") is None

    def test_remove_unknown_fails(self, pool_server):
        result = server.remove_node(None, name="ghost")
        assert isinstance(result, CallToolResult)
        assert result.model_dump(by_alias=True)["isError"]


class TestBenchmarkNode:
    def test_attach_inline_profile(self, pool_server):
        pool, _fakes, _state = pool_server
        result = server.benchmark_node(None, name="a", profile={
            "meta": {"cpu": "test"},
            "results": {"booleans": {"fuse": [{"seconds": 0.1}, {"seconds": 0.3}]}},
        })
        data = _json(result)
        assert data["node"] == "a"
        assert data["costs"]["booleans"] == pytest.approx(0.2)
        assert pool.registry.get("a").benchmark["costs"]["booleans"] == pytest.approx(0.2)

    def test_requires_exactly_one_source(self, pool_server):
        neither = server.benchmark_node(None, name="a")
        assert isinstance(neither, CallToolResult)
        both = server.benchmark_node(None, name="a", path="/tmp/x.json", profile={})
        assert isinstance(both, CallToolResult)

    def test_bad_profile_fails(self, pool_server):
        result = server.benchmark_node(None, name="a", profile={"results": "nope"})
        assert isinstance(result, CallToolResult)
        assert result.model_dump(by_alias=True)["isError"]


class TestRouting:
    def test_affinity_routes_to_owner(self, pool_server):
        pool, _fakes, _state = pool_server
        pool.router.assign_document("DocX", node="b")
        token = server._routing_doc_name.set("DocX")
        try:
            connection = server.get_freecad_connection()
        finally:
            server._routing_doc_name.reset(token)
        assert connection.name == "b"

    def test_policy_selection_without_affinity(self, pool_server):
        _pool, _fakes, _state = pool_server
        connection = server.get_freecad_connection()
        assert connection.name in ("a", "b")

    def test_down_owner_raises_clear_error(self, pool_server):
        pool, _fakes, _state = pool_server
        pool.router.assign_document("DocX", node="a")
        pool.router.mark_down("a")
        token = server._routing_doc_name.set("DocX")
        try:
            with pytest.raises(Exception, match="not available on any healthy pool node"):
                server.get_freecad_connection()
        finally:
            server._routing_doc_name.reset(token)

    def test_create_document_records_affinity(self, pool_server):
        pool, _fakes, _state = pool_server
        result = server.create_document(None, "DocX")
        # The tool picks a node (tie-break 'a') and binds the affinity to the
        # document's actual name.
        owner = pool.router.resolve_document("DocX")
        assert owner in ("a", "b")
        assert not isinstance(result, CallToolResult)


class TestTaskTools:
    def test_submit_and_status(self, pool_server):
        _pool, _fakes, _state = pool_server
        data = _json(server.submit_pool_task(None, code="print(1)"))
        task_id = data["task_id"]
        assert data["state"] == "pending"
        status = _json(server.get_pool_task_status(None, task_id=task_id))
        assert status["state"] == "pending"

    def test_list_empty(self, pool_server):
        _pool, _fakes, _state = pool_server
        data = _json(server.get_pool_task_status(None))
        assert data["tasks"] == []

    def test_unknown_task_status(self, pool_server):
        _pool, _fakes, _state = pool_server
        result = server.get_pool_task_status(None, task_id="ghost")
        assert isinstance(result, CallToolResult)
        assert result.model_dump(by_alias=True)["isError"]