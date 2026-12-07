# Node pool

[Back to README](../README.md) · [Tools](tools.md) · [Русский](ru/node-pool.md)

The node pool lets one MCP server drive **several FreeCAD instances** (nodes)
and spread work across them. It is the foundation for group work on a project:
each node runs its own documents, and the server routes calls to the node that
owns a document or is best suited for the work.

> The pool coordinates **tasks**, not a shared file. FreeCAD cannot merge two
> people editing the same `.FCStd`, so a project is coordinated through files
> (one part — one file, master assembly via App Link), not through simultaneous
> editing of one document.

The pool is **opt-in**. Without a registry the server keeps its legacy
single-connection behaviour (one `--host`/`--rpc-port`).

## Enable the pool

Point the server at a registry file with `--nodes` or `FREECAD_MCP_NODES`:

```sh
freecad-mcp --nodes ~/.config/freecad-mcp/nodes.json
# or
FREECAD_MCP_NODES=~/.config/freecad-mcp/nodes.json freecad-mcp
```

The file must exist; an invalid one stops startup with a clear error. When a
pool is active, `--host`/`--rpc-port` are ignored.

## Registry format

```json
{
  "version": 1,
  "nodes": [
    {
      "name": "ws01",
      "host": "localhost",
      "port": 9875,
      "token": null,
      "labels": ["gui", "fast"],
      "weight": 1.0,
      "enabled": true,
      "benchmark": null
    },
    {
      "name": "farm01",
      "host": "10.0.0.20",
      "port": 9875,
      "token": "secret",
      "labels": ["headless"],
      "weight": 3.0,
      "enabled": true,
      "benchmark": {"costs": {"booleans": 0.2, "part_design": 1.0}}
    }
  ],
  "routing": {
    "default_policy": "capability",
    "max_retries": 2,
    "max_concurrent_tasks": 4
  }
}
```

- `name` — unique routing key (letters, digits, `_`, `-`).
- `host`/`port` — the node's addon RPC. A remote FreeCAD, or another instance
  on this host.
- `token` — the addon auth token when one is set.
- `weight` — scales the node's share of new work (positive).
- `labels` — free-form tags.
- `benchmark` — a capacity profile (see below); `null` until attached.
- `routing.default_policy` — `capability` (default), `round_robin` or
  `least_load`.
- `routing.max_retries` / `max_concurrent_tasks` — task queue limits.

You can edit the file by hand, or manage nodes through the tools below (which
write the file back).

## Node tools

| Tool | Purpose |
| --- | --- |
| `list_nodes` | Nodes with health, weight, load, owned documents, benchmark costs. |
| `add_node` | Register a node by hand (`check: false` skips the reachability ping). |
| `remove_node` | Remove a node and release the documents it owned. |
| `benchmark_node` | Attach a benchmark capacity profile from a JSON report. |
| `pool_status` | Pool health, routing config, task-queue counters. |
| `submit_pool_task` | Queue Python code to run asynchronously on a node. |
| `get_pool_task_status` | Follow one task or list tasks. |

`add_node`, `remove_node`, `benchmark_node` and `submit_pool_task` are hidden in
restricted mode (they are owner-level operations); `list_nodes`, `pool_status`
and `get_pool_task_status` stay visible as read-only diagnostics.

Example — register a node and score it:

```json
{"name": "farm01", "host": "10.0.0.20", "port": 9875, "token": "secret", "weight": 3.0}
```

then attach a profile produced on that node (see [Benchmarks](#benchmarks)).

## Routing

Every tool call is routed by the server:

1. **Document affinity.** `create_document` picks a node and binds the
   document's *actual* (sanitised) name to it. Later calls that name the
   document go to its owner. If the owner is down, the call fails with a clear
   message — restore the node or reopen the saved document elsewhere.
2. **Capability/load.** Document-less work (and new documents) go to the
   healthy node with the best score: `weight / benchmark_cost / (1 + load)`.
   Without a benchmark the cost is neutral, so weight and load decide.

Affinity lives in memory (a restart forgets it; saved documents are reopened
from their file on demand).

## Async tasks

Long geometry work belongs in the task queue rather than a blocking tool call:

```json
{"code": "import FreeCAD as App, Part; ...", "task_class": "booleans"}
```

`submit_pool_task` returns a task id; a background dispatcher assigns it to a
node (affinity first, then capability/load), launches it with the node's
`execute_code_async` (so the FreeCAD GUI thread is never blocked) and polls
until it finishes. `get_pool_task_status` follows progress. If a node becomes
unreachable, the task **fails over** to another healthy node (up to
`max_retries`); a code error on a healthy node is not retried.

## Benchmarks

Capacity profiles come from [`benchmark_freecad.py`](../scripts/benchmark_freecad.py),
run **on the node's machine**:

```sh
freecadcmd-daily scripts/benchmark_freecad.py -- --json bench-farm01.json
```

Copy the JSON to the server and attach it:

```json
{"name": "farm01", "path": "/path/to/bench-farm01.json"}
```

The profile reduces each task family (`booleans`, `part_design`,
`measurements`, `techdraw`, `meshing`) to a median cost; routing then prefers a
node that benchmarks fastest for the work at hand.

## Many instances on one host

The launcher that starts a FreeCAD GUI on demand is parameterised by
environment, so one host can run several isolated instances. Use the template
unit `scripts/freecad-mcp-launcher@.service`, which reads
`~/.config/freecad-mcp/launcher-<i>.env`:

```ini
# ~/.config/freecad-mcp/launcher-2.env
DISPLAY=:0
LAUNCHER_PORT=9878
LAUNCHER_RPC_PORT=9877
LAUNCHER_SCOPE_UNIT=freecad-gui-2
LAUNCHER_FREECAD_BIN=freecad
```

```sh
cp scripts/freecad-mcp-launcher@.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now freecad-mcp-launcher@2.service
```

Register each instance in the registry with its own `host:port`
(`localhost:9877` here). The single-instance `freecad-mcp-launcher.service`
(installed by `install_addon.py --launcher`) is the special case `:9876 -> :9875`.

## Limitations

- No simultaneous editing of one document (FreeCAD has no merge); coordinate a
  project through files and App Link assemblies.
- Document affinity is in-memory; a server restart forgets it.
- A document whose owner node died is not auto-migrated — restore the node or
  reopen the saved file.
- Volume FEM meshing is unavailable headless without gmsh/netgen (the
  benchmark reports this); CalculiX (ccx) solves pre-meshed models.