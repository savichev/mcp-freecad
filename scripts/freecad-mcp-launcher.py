#!/usr/bin/env python3
"""FreeCAD MCP launcher: start the FreeCAD GUI on demand and proxy its RPC.

Listens on 127.0.0.1:9876 (the port is chosen by the MCP server through
FREECAD_MCP_RPC_PORT). For every incoming TCP connection:
- if the addon RPC (:9875) is unreachable and no freecad process is alive,
  start the FreeCAD binary (DISPLAY comes from the unit environment) and wait
  for the RPC to appear;
- then proxy the connection to the addon unchanged.

Purpose: the mcp-freecad container cannot start host processes, while the MCP
server dials 9875; the launcher holds that "door" and brings the GUI up on
demand. If the GUI is alive but its RPC is down (stopped by hand), the process
is NOT restarted -- unsaved documents would be lost -- the connection is just
proxied.

The GUI runs in its own transient unit (`freecad-gui.scope`) via
`systemd-run --user --scope`, so restarting the launcher unit does not kill the
GUI or its open documents. Manage it with `systemctl --user status/stop
freecad-gui.scope`.
"""
import os
import socket
import socketserver
import subprocess
import threading
import time
import xmlrpc.client

LISTEN_HOST = os.environ.get("LAUNCHER_HOST", "127.0.0.1")
LISTEN_PORT = int(os.environ.get("LAUNCHER_PORT", "9876"))
RPC_HOST = "127.0.0.1"
RPC_PORT = int(os.environ.get("LAUNCHER_RPC_PORT", "9875"))
FREECAD_BIN = os.environ.get("LAUNCHER_FREECAD_BIN", "freecad")
STARTUP_TIMEOUT = float(os.environ.get("LAUNCHER_STARTUP_TIMEOUT", "180"))
# The GUI starts in its own transient unit (freecad-gui.scope), not in the
# launcher's cgroup: restarting the launcher unit leaves the GUI and its open
# documents untouched.
SCOPE_UNIT = os.environ.get("LAUNCHER_SCOPE_UNIT", "freecad-gui")

_launch_lock = threading.Lock()


def log(msg):
    print(f"[freecad-mcp-launcher] {msg}", flush=True)


class _TimeoutTransport(xmlrpc.client.Transport):
    """ServerProxy does not accept a timeout argument -- set it on the connection."""

    def __init__(self, timeout, **kwargs):
        super().__init__(**kwargs)
        self._timeout = timeout

    def make_connection(self, host):
        conn = super().make_connection(host)
        conn.timeout = self._timeout
        return conn


def addon_responding(timeout=3.0):
    """The port answers AND the addon answers a ping.

    A bare TCP connect is not enough: the port opens before the addon is ready,
    and the MCP server's first version check would hit "RPC connection lost".
    The addon's ping is a plain return True that does not use the GUI thread, so
    it is not blocked by long operations. A 401/403 means the server answered
    (addon ready, token missing).
    """
    try:
        proxy = xmlrpc.client.ServerProxy(
            f"http://{RPC_HOST}:{RPC_PORT}",
            transport=_TimeoutTransport(timeout=timeout),
        )
        proxy.ping()
        return True
    except xmlrpc.client.ProtocolError as e:
        return e.errcode in (401, 403)
    except Exception:
        return False


def _proc_state(pid):
    """Process state from /proc/<pid>/stat ('Z' = zombie); None on error."""
    try:
        with open(f"/proc/{pid}/stat") as f:
            data = f.read()
        # comm may contain spaces and parentheses; the state is the field after
        # the last ')'.
        return data.rsplit(")", 1)[1].split()[0]
    except (OSError, IndexError):
        return None


def freecad_process_running():
    """Is this launcher's FreeCAD GUI alive?

    The GUI runs in its own transient scope (``{SCOPE_UNIT}.scope``), so detect
    it by that cgroup rather than by process name: the MCP server (``freecad-mcp``)
    and headless tools also carry a ``freecad`` comm, and mistaking them for the
    GUI used to suppress the on-demand start -- and would collide between
    multi-instance launchers, each of which owns a distinct scope.
    """
    scope_marker = f"/{SCOPE_UNIT}.scope"
    me = os.getuid()
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            if os.stat(f"/proc/{entry}").st_uid != me:
                continue
            with open(f"/proc/{entry}/cgroup", encoding="utf-8", errors="replace") as f:
                cgroup = f.read()
            if scope_marker not in cgroup:
                continue
            if _proc_state(entry) == "Z":
                continue
            return True
        except OSError:
            continue
    return False


def _reap(proc, failure):
    """Reap the systemd-run child and report the startup failure reason.

    Without this a dead systemd-run would stay a zombie with the launcher as
    parent, and freecad_process_running() would mistake it for a live GUI.
    """
    err = ""
    if proc.stderr:
        try:
            err = proc.stderr.read().decode(errors="replace").strip()
        except (OSError, ValueError):
            pass
    code = proc.wait()
    if code != 0:
        reason = f"systemd-run exit code {code}: {err or '(no output)'}"
        failure["reason"] = reason
        log(reason)


def ensure_freecad():
    """Try to bring the RPC up; return True once the addon responds."""
    if addon_responding():
        return True
    with _launch_lock:
        if addon_responding():
            return True
        if freecad_process_running():
            log(f"FreeCAD process is alive but RPC :{RPC_PORT} is down; "
                "not restarting it (unsaved documents would be lost)")
            return False
        display = os.environ.get("DISPLAY", ":0")
        log(f"Starting {FREECAD_BIN} in {SCOPE_UNIT}.scope (DISPLAY={display})")
        proc = subprocess.Popen(
            [
                "systemd-run", "--user", "--scope",
                f"--unit={SCOPE_UNIT}",
                f"--setenv=DISPLAY={display}",
                # Tell the addon which RPC port to bind so several instances on
                # one host do not collide on the default 9875; it matches the
                # port this launcher proxies to (LAUNCHER_RPC_PORT).
                f"--setenv=FREECAD_MCP_RPC_PORT={RPC_PORT}",
                FREECAD_BIN,
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        failure = {}
        threading.Thread(target=_reap, args=(proc, failure), daemon=True).start()
        deadline = time.monotonic() + STARTUP_TIMEOUT
        absent_since = None
        while time.monotonic() < deadline:
            if addon_responding():
                log(f"FreeCAD RPC is up on :{RPC_PORT}")
                return True
            if "reason" in failure:
                log(f"Startup failed: {failure['reason']}")
                return False
            # The GUI appears asynchronously (systemd-run creates the scope), so
            # a missing process in the first seconds is not a failure.
            if freecad_process_running():
                absent_since = None
            elif absent_since is None:
                absent_since = time.monotonic()
            elif time.monotonic() - absent_since > 10:
                log("FreeCAD process did not appear within 10s of launch")
                return False
            time.sleep(1)
        log(f"FreeCAD RPC did not come up within {STARTUP_TIMEOUT:.0f}s")
        return addon_responding()


def _pump(src, dst):
    try:
        while True:
            data = src.recv(65536)
            if not data:
                break
            dst.sendall(data)
    except OSError:
        pass
    finally:
        try:
            dst.shutdown(socket.SHUT_WR)
        except OSError:
            pass


class Handler(socketserver.BaseRequestHandler):
    def handle(self):
        ensure_freecad()
        try:
            upstream = socket.create_connection((RPC_HOST, RPC_PORT), timeout=5)
        except OSError as e:
            log(f"Upstream :{RPC_PORT} unreachable after ensure: {e}")
            return
        try:
            self.request.settimeout(None)
            upstream.settimeout(None)
            t = threading.Thread(target=_pump, args=(self.request, upstream), daemon=True)
            t.start()
            _pump(upstream, self.request)
            t.join(timeout=1)
        finally:
            upstream.close()


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def main():
    server = Server((LISTEN_HOST, LISTEN_PORT), Handler)
    log(f"Listening on {LISTEN_HOST}:{LISTEN_PORT}, FreeCAD RPC -> {RPC_HOST}:{RPC_PORT}")
    server.serve_forever()


if __name__ == "__main__":
    main()