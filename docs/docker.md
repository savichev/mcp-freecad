# Running the MCP server in Docker

[Back to README](../README.md) · [Configuration](configuration.md) · [Русский](ru/docker.md)

If you would rather not install Python or uv on your host, you can run the MCP
server in Docker. FreeCAD and the addon still run on the host; the container only
holds the MCP server and its Python dependencies.

`execute_code_headless` runs inside the container and requires FreeCADCmd there.
This image does not include it; use a native MCP installation or extend the image
if you need that tool. Files used by container-side tools must also be mounted
into the container.

## Pre-built image from GitHub Container Registry

Every version tag publishes a multi-architecture (`linux/amd64`, `linux/arm64`)
image to GHCR. Pull it instead of building from source — the image is public, so
no login is required:

```bash
docker pull ghcr.io/savichev/mcp-freecad:latest
```

Then use `ghcr.io/savichev/mcp-freecad:latest` wherever the commands below use the
locally built `freecad-mcp` tag, or retag it once so the rest works unchanged:

```bash
docker tag ghcr.io/savichev/mcp-freecad:latest freecad-mcp
```

Pin an exact release with `ghcr.io/savichev/mcp-freecad:0.5.0` (or `:0.5` for the
minor line); `latest` tracks the newest release.

## Linux: host networking (recommended)

```bash
docker build -t freecad-mcp .
docker run --rm --init --network host freecad-mcp
```

With `--network host` the container shares your machine's loopback, so it reaches
the addon at `localhost:9875` and serves MCP at `http://localhost:8000/mcp`. Nothing
else needs configuring: the addon keeps its default loopback-only setting, and the
server listens on `127.0.0.1` only, so no token is required. This works on Linux
only; on Docker Desktop (Mac, Windows) use the bridge setup below.

Application options go after the image name and replace the image's default
arguments, so repeat `--transport streamable-http` when customizing the service:

```bash
docker run --rm --init --network host freecad-mcp \
  --transport streamable-http --listen-port 9000
```

To require a token, export `FREECAD_MCP_LISTEN_TOKEN` and pass Docker's environment
option **before** the image name:

```bash
docker run --rm --init --network host -e FREECAD_MCP_LISTEN_TOKEN freecad-mcp
```

Alternatively, append `--transport streamable-http --listen-token <token>` after
the image name; the environment variable avoids exposing the token in arguments.

## Start the FreeCAD GUI on demand (optional launcher)

**What it is for:** in the host-networking setup the container's MCP server reaches
the addon at `localhost:9875` — but only when the FreeCAD GUI is already open. The
container cannot start host processes, so it cannot open FreeCAD by itself. The
launcher removes that constraint: it lives on the host, listens on `127.0.0.1:9876`,
starts the FreeCAD GUI on the first request and proxies the RPC to the addon, so the
containerised server works even when FreeCAD is closed. The GUI runs in its own
`freecad-gui.scope`, so restarting the launcher never closes your documents; if the
GUI is alive but its RPC was stopped by hand, the launcher proxies without
restarting it (again, no lost documents).

**Pair it with the addon auto-start.** The launcher brings the GUI up, but the RPC
server still has to listen. With **Auto-Start Server** enabled (MCP Addon workbench →
**FreeCAD MCP** menu; saved in `freecad_mcp_settings.json`), the RPC server starts by
itself as soon as the launcher-started GUI finishes loading — the whole on-demand
chain becomes hands-off: request → GUI starts → RPC starts → proxy. Without
auto-start you would still have to click **Start RPC Server** after the launcher
raises the GUI. See [Configuration](configuration.md#auto-start-rpc-server).

Install it alongside the addon (Linux only):

```bash
python3 scripts/install_addon.py --launcher
```

The launcher defaults to a `freecad` binary; pass `--launcher-bin freecad-daily`
(or your own) to record it as `LAUNCHER_FREECAD_BIN` in the unit. Further tuning
lives in the unit's environment: `LAUNCHER_PORT` (9876), `LAUNCHER_RPC_PORT`
(9875), `LAUNCHER_STARTUP_TIMEOUT` (180 s), `LAUNCHER_SCOPE_UNIT`
(`freecad-gui`).

Point the MCP server at the launcher rather than the addon directly with
`FREECAD_MCP_RPC_PORT=9876`. Manage the GUI itself via `systemctl --user
status/stop freecad-gui.scope`.

## Connect your MCP client

**Clients that support HTTP servers** (Claude Code, Cursor, VS Code and others).
For Claude Code:

```bash
claude mcp add --transport http freecad http://localhost:8000/mcp
```

Or in a project `.mcp.json`; most clients accept the same shape, though the
field names (`type`, `url`, `headers`) vary slightly, so check your client's docs:

```json
{
  "mcpServers": {
    "freecad": { "type": "http", "url": "http://localhost:8000/mcp" }
  }
}
```

Keep the container running while you work. If you set a listen token, add the
header `Authorization: Bearer <token>` (`--header` for `claude mcp add`, or
`"headers": { "Authorization": "Bearer ..." }` in the JSON).

**Claude Desktop** takes local servers from `claude_desktop_config.json` as
commands, not URLs, and its remote-server support is not meant for `localhost`.
Let it start the container itself over stdio instead. This needs no port, no token
and no running container, because Claude Desktop launches it on demand:

```json
{
  "mcpServers": {
    "freecad": {
      "command": "docker",
      "args": ["run", "-i", "--rm", "--init", "--network", "host",
               "freecad-mcp", "--transport", "stdio"]
    }
  }
}
```

Use `-i`, never `-t`: a terminal corrupts the protocol stream. This form works with
any client that launches commands, including Claude Code
(`claude mcp add freecad -- docker run ...`). With stdio there is no network
listener at all, so it is the lowest-risk way to run the container.

FreeCAD does not have to be running when the server starts. Each tool call
connects to the addon when it is made, so start FreeCAD and its RPC server whenever
you like.

## Bridge networking (Docker Desktop, or if you avoid host networking)

Without host networking the container reaches FreeCAD through
`host.docker.internal`, which requires opening up the addon:

```bash
export FREECAD_MCP_LISTEN_TOKEN="$(openssl rand -hex 32)"
docker run --rm --init \
  --add-host=host.docker.internal:host-gateway \
  -e FREECAD_MCP_LISTEN_TOKEN \
  -p 127.0.0.1:8000:8000 \
  freecad-mcp --transport streamable-http --listen-host 0.0.0.0 \
  --host host.docker.internal
```

- In FreeCAD, enable **Remote Connections** in the addon, restart the RPC server,
  and add the Docker bridge subnet (see `docker network inspect bridge`, often
  `172.17.0.0/16`) to **Allowed IPs**. If the addon has a token set, also pass
  `-e FREECAD_MCP_TOKEN`.
- Your host firewall may block traffic from the Docker bridge to port 9875. If the
  container times out connecting to FreeCAD, allow it, or use host networking.
- The container refuses to start without a token because it listens on all of its
  interfaces. Always publish the port as `127.0.0.1:8000:8000`, never `8000:8000`.
- Clients send `Authorization: Bearer <token>`, as described above.
- If you publish a different host port (for example `127.0.0.1:9000:8000`),
  also pass `--allowed-host localhost:9000 --allowed-host 127.0.0.1:9000` so the
  HTTP Host check accepts the address your client uses.

### Running without a token

If your client cannot send an Authorization header, you can opt out by adding
`--allow-insecure-remote` and dropping `-e FREECAD_MCP_LISTEN_TOKEN`:

```bash
docker run --rm --init \
  --add-host=host.docker.internal:host-gateway \
  -p 127.0.0.1:8000:8000 \
  freecad-mcp --transport streamable-http --listen-host 0.0.0.0 \
  --host host.docker.internal --allow-insecure-remote
```

> [!WARNING]
> Without a token, anything that can reach the port can run arbitrary Python in
> your FreeCAD session through `execute_code`. Do this only when the port is
> published on `127.0.0.1`. Publishing it as `-p 8000:8000` or `-p 0.0.0.0:8000:8000`
> exposes your machine to your whole network.

See [Configuration](configuration.md#http-and-sse-transports) for all HTTP options.
