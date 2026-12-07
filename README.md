# FreeCAD MCP

**English** · [Русский](README.ru.md)

Control FreeCAD from Claude Desktop and other MCP clients. Create and edit models,
run Python scripts, inspect documents, run FEM analyses, build TechDraw drawings,
measure shapes, exchange CAD files and drive parametric designs through
spreadsheets and expressions.

This project is based on [neka-nat/freecad-mcp](https://github.com/neka-nat/freecad-mcp)
(MIT) and extends it with protocol 7: drawing pages and DXF/SVG/PDF export,
mass properties with interference checks, file import/export, document
save/close, spreadsheet read/write and expression binding.

## Demo

Design a flange:

![Designing a flange in FreeCAD](./assets/freecad_mcp4.gif)

See [more demos and examples](docs/examples.md) for a toy car, modelling from a
2D drawing, and agent integrations.

## Quick start

You need FreeCAD and [uv / uvx](https://docs.astral.sh/uv/guides/tools/).
FreeCAD MCP has two components: an addon running inside FreeCAD and an MCP server
launched by your client.

> **Prefer Docker?** The MCP server also runs as a ready-made multi-architecture
> image on GitHub Container Registry — pull it instead of building from source:
>
> ```bash
> docker pull ghcr.io/savichev/mcp-freecad:latest
> ```
>
> See the [Docker guide](docs/docker.md) for run options (host networking,
> Claude Desktop over stdio, bridge network).

### 1. Install and start the FreeCAD addon

```bash
git clone https://github.com/savichev/mcp-freecad.git
cd mcp-freecad
python3 scripts/install_addon.py
```

`scripts/install_addon.py` links `addon/FreeCADMCP` into your [FreeCAD addon directory](docs/installation.md#addon-directory)
(Linux default `~/.local/share/FreeCAD/Mod`); use `--copy` for a real copy or `--mod-dir`
for another location, and `--check` to confirm the running server picked it up. Restart
FreeCAD, select the **MCP Addon** workbench and click **Start RPC Server** in the
**FreeCAD MCP** toolbar.

See the [installation guide](docs/installation.md) for platform-specific commands
and screenshots.

### 2. Connect Claude Desktop

Add the following entry to `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "freecad": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/savichev/mcp-freecad.git", "freecad-mcp"]
    }
  }
}
```

The `--from git+...` form installs the server from this repository. The
`freecad-mcp` name on PyPI is the upstream package, not this fork, so plain
`uvx freecad-mcp` would install the wrong code.

Restart Claude Desktop to load the configuration, keep FreeCAD open with its RPC
server running, and ask Claude to create a model. Connections use `localhost` by
default.

## Docker

The container holds only the MCP server; FreeCAD and the addon stay on the host.

A ready-made multi-architecture image is published on GitHub Container Registry —
pull it instead of building from source:

```bash
docker pull ghcr.io/savichev/mcp-freecad:latest
docker run --rm --init --network host ghcr.io/savichev/mcp-freecad:latest
```

With `--network host` the container reaches the addon at `localhost:9875` and
serves MCP at `http://localhost:8000/mcp` — no tokens or extra setup (Linux only).
The build-from-a-cloned-repository variant is `docker build -t freecad-mcp .`,
then the same run with the `freecad-mcp` tag. Bridge networking, Claude Desktop
over stdio and the no-token variant — [docs/docker.md](docs/docker.md).

`execute_code_headless` is unavailable in the image (no FreeCADCmd inside).

## Documentation

| Guide | Contents |
| --- | --- |
| [Installation](docs/installation.md) | Addon directories, setup screenshots, running from source |
| [Configuration](docs/configuration.md) | Auto-start, text feedback, remote connections, HTTP transport |
| [Restricted mode](docs/restricted-mode.md) | Opt-in typed CAD operations, document scope, and disabled Python tools |
| [Docker](docs/docker.md) | Running the MCP server in a container, client setup, networking |
| [Tools](docs/tools.md) | Available tools, screenshots, FEM analysis, drawings, measurements, files, spreadsheets |
| [Node pool](docs/node-pool.md) | Drive several FreeCAD nodes from one server: routing, benchmarks, async tasks |
| [Code execution](docs/execution.md) | GUI execution, background jobs, headless scripts, timeout troubleshooting |
| [Demos and examples](docs/examples.md) | Design demos, FEM example, ADK and LangChain integrations |
| [Руководство на русском](README.ru.md) | Полная пользовательская документация на русском языке |

## License

MIT — see [LICENSE](LICENSE). Based on [neka-nat/freecad-mcp](https://github.com/neka-nat/freecad-mcp).