#!/usr/bin/env python3
"""Install or update the FreeCADMCP addon inside a FreeCAD Mod directory.

The addon must live in FreeCAD's Mod directory to be loaded. Two modes:

  symlink (default)   Link Mod/FreeCADMCP to the repository copy — edits in
                      the repository take effect on the next FreeCAD start,
                      with no copy step to forget (stale copies used to hide
                      fixes: the running process kept executing old code).
  --copy              Make a real copy and leave no __pycache__ behind.

--check compares the repository version (package.xml) against the running
RPC server (get_rpc_status); use it after restarting FreeCAD to confirm the
loaded addon is the installed one. Symlink installation additionally depends
on FreeCAD following symlinks when scanning Mod directories — --check after
a restart is the verification.

--launcher additionally installs the optional FreeCAD GUI launcher: a Linux
systemd user service that starts the FreeCAD GUI on demand for a containerised
MCP server and proxies its RPC (:9876 -> :9875). The addon installation still
runs as usual. Pass --launcher-bin to record a specific FreeCAD binary (e.g.
freecad-daily) as LAUNCHER_FREECAD_BIN in the unit. It also installs the
multi-instance template unit freecad-mcp-launcher@.service (not enabled — start
instances with freecad-mcp-launcher@<N>.service and a
~/.config/freecad-mcp/launcher-<N>.env file).

Examples:
  python3 scripts/install_addon.py                 # symlink, default Mod dir
  python3 scripts/install_addon.py --copy          # real copy
  python3 scripts/install_addon.py --check         # compare with the server
  python3 scripts/install_addon.py --launcher      # addon + GUI launcher
"""

import argparse
import os
import re
import shutil
import subprocess
import sys
import xmlrpc.client
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
ADDON_SOURCE = REPO_ROOT / "addon" / "FreeCADMCP"
PACKAGE_XML = ADDON_SOURCE / "package.xml"
LAUNCHER_SCRIPT = REPO_ROOT / "scripts" / "freecad-mcp-launcher.py"
LAUNCHER_UNIT = REPO_ROOT / "scripts" / "freecad-mcp-launcher.service"
LAUNCHER_TEMPLATE_UNIT = REPO_ROOT / "scripts" / "freecad-mcp-launcher@.service"


def repo_version() -> str:
    text = PACKAGE_XML.read_text(encoding="utf-8")
    match = re.search(r"<version>([^<]+)</version>", text)
    if not match:
        raise SystemExit(f"Could not read the version from {PACKAGE_XML}")
    return match.group(1)


def default_mod_dir() -> Path:
    if sys.platform.startswith("linux"):
        return Path.home() / ".local" / "share" / "FreeCAD" / "Mod"
    raise SystemExit("Pass --mod-dir explicitly for your platform's Mod directory")


def remove_existing(target: Path) -> str:
    """Remove a previous installation; return a description of what it was."""
    if target.is_symlink():
        destination = os.readlink(target)
        target.unlink()
        return f"symlink -> {destination}"
    if target.is_dir():
        shutil.rmtree(target)
        return "copied directory"
    if target.exists():
        target.unlink()
        return "single file"
    return "nothing"


def install_symlink(target: Path) -> None:
    previous = remove_existing(target)
    target.symlink_to(ADDON_SOURCE, target_is_directory=True)
    print(f"Installed symlink: {target} -> {ADDON_SOURCE} (was: {previous})")
    print("Restart FreeCAD to apply; then verify with --check.")


def install_copy(target: Path) -> None:
    previous = remove_existing(target)
    shutil.copytree(ADDON_SOURCE, target,
                    ignore=shutil.ignore_patterns("__pycache__"))
    print(f"Installed copy: {target} (was: {previous})")
    print("Restart FreeCAD to apply; then verify with --check.")


def check(host: str, port: int, token: str | None) -> int:
    version = repo_version()
    headers = [("Authorization", f"Bearer {token}")] if token else []
    proxy = xmlrpc.client.ServerProxy(
        f"http://{host}:{port}", headers=headers, allow_none=True,
    )
    try:
        status = proxy.get_rpc_status()
    except xmlrpc.client.ProtocolError as exc:
        # The server answered, so it is running: report the HTTP status and
        # the token hint instead of telling the user to start FreeCAD.
        print(f"CHECK FAILED: the server at {host}:{port} answered "
              f"HTTP {exc.errcode}: {exc.errmsg}")
        if exc.errcode in (401, 403):
            print("The request was not authenticated — pass the addon's token "
                  "with --token (or FREECAD_MCP_TOKEN).")
        return 1
    except Exception as exc:
        print(f"CHECK FAILED: no RPC server at {host}:{port}: {exc}")
        print("Start FreeCAD with the addon ('Start RPC Server' in the "
              "toolbar), then re-run --check.")
        return 1
    installed = status.get("addon_version") if isinstance(status, dict) else None
    print(f"repository version: {version}; server addon_version: {installed}")
    if installed == version:
        print("CHECK OK: the running server uses the repository addon.")
        return 0
    print("CHECK MISMATCH: the server runs a different addon version — "
          "restart FreeCAD (or fix the installation) and re-run --check.")
    return 1


def install_launcher(launcher_bin: str | None) -> None:
    """Install the FreeCAD GUI launcher (Linux, systemd user service).

    Copies the launcher script to ~/.local/bin and the single-instance unit to
    ~/.config/systemd/user, then enables and restarts that service. Also
    installs the multi-instance template unit ``freecad-mcp-launcher@.service``
    (installed but not enabled — start instances with
    ``systemctl --user enable --now freecad-mcp-launcher@<N>.service`` after
    creating ``~/.config/freecad-mcp/launcher-<N>.env``). Restarting the
    single service is safe for open documents: the GUI lives in its own
    transient scope, so a launcher restart never kills it.
    """
    if not sys.platform.startswith("linux"):
        raise SystemExit(
            "The FreeCAD GUI launcher needs Linux with systemd user services; "
            "omit --launcher on other platforms."
        )
    for src in (LAUNCHER_SCRIPT, LAUNCHER_UNIT, LAUNCHER_TEMPLATE_UNIT):
        if not src.is_file():
            raise SystemExit(f"Launcher source not found: {src}")

    bin_dir = Path.home() / ".local" / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    launcher_dest = bin_dir / "freecad-mcp-launcher.py"
    shutil.copy2(LAUNCHER_SCRIPT, launcher_dest)
    launcher_dest.chmod(0o755)

    systemd_dir = Path.home() / ".config" / "systemd" / "user"
    systemd_dir.mkdir(parents=True, exist_ok=True)
    unit_dest = systemd_dir / "freecad-mcp-launcher.service"
    unit_text = LAUNCHER_UNIT.read_text(encoding="utf-8")
    if launcher_bin:
        unit_text = unit_text.replace(
            "Environment=DISPLAY=:0\n",
            f"Environment=DISPLAY=:0\nEnvironment=LAUNCHER_FREECAD_BIN={launcher_bin}\n",
        )
    unit_dest.write_text(unit_text, encoding="utf-8")
    # The template unit is installed verbatim (its per-instance settings come
    # from ~/.config/freecad-mcp/launcher-<N>.env), and is not enabled here.
    template_dest = systemd_dir / "freecad-mcp-launcher@.service"
    shutil.copy2(LAUNCHER_TEMPLATE_UNIT, template_dest)

    for action in (["daemon-reload"],
                   ["enable", "freecad-mcp-launcher.service"],
                   ["restart", "freecad-mcp-launcher.service"]):
        subprocess.run(["systemctl", "--user", *action], check=True)

    print(f"Installed launcher {launcher_dest} and unit {unit_dest}")
    print(f"Installed template unit {template_dest} (enable instances separately)")
    if launcher_bin:
        print(f"  recorded LAUNCHER_FREECAD_BIN={launcher_bin}")
    print("Service enabled and started; restarting it later applies code changes "
          "without killing the FreeCAD GUI (separate scope).")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Install or update the FreeCADMCP addon in a FreeCAD Mod directory")
    parser.add_argument("--mod-dir", type=Path, default=None,
                        help="FreeCAD Mod directory (Linux default: ~/.local/share/FreeCAD/Mod)")
    parser.add_argument("--copy", action="store_true",
                        help="install a real copy instead of a symlink")
    parser.add_argument("--check", action="store_true",
                        help="compare the repository version with the running RPC server")
    parser.add_argument("--host", default="localhost")
    parser.add_argument("--port", type=int, default=9875)
    parser.add_argument("--token", default=os.environ.get("FREECAD_MCP_TOKEN"),
                        help="RPC auth token (default: FREECAD_MCP_TOKEN)")
    parser.add_argument("--launcher", action="store_true",
                        help="also install the optional FreeCAD GUI launcher "
                             "(Linux systemd user service that starts the GUI on "
                             "demand for the containerised MCP server)")
    parser.add_argument("--launcher-bin", default=None,
                        help="FreeCAD binary for the launcher, recorded as "
                             "LAUNCHER_FREECAD_BIN in the unit (e.g. freecad-daily)")
    args = parser.parse_args()

    if not ADDON_SOURCE.is_dir():
        raise SystemExit(f"Addon source not found: {ADDON_SOURCE}")

    if args.check:
        return check(args.host, args.port, args.token)

    if args.launcher:
        install_launcher(args.launcher_bin)

    mod_dir = args.mod_dir or default_mod_dir()
    if not mod_dir.is_dir():
        raise SystemExit(
            f"Mod directory does not exist: {mod_dir} (create it or pass --mod-dir)")
    target = mod_dir / "FreeCADMCP"
    if args.copy:
        install_copy(target)
    else:
        install_symlink(target)
    return 0


if __name__ == "__main__":
    sys.exit(main())