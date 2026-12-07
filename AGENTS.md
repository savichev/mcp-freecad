# Repository Guidelines

## Project Structure & Module Organization
`src/freecad_mcp/` contains the packaged MCP server and CLI entrypoint exposed as `freecad-mcp`. `addon/FreeCADMCP/` is the FreeCAD addon loaded inside FreeCAD, with XML-RPC and toolbar logic under `rpc_server/`; feature logic lives in focused modules there (`drawings`, `measurements`, `file_transfer`, `sheets`, `object_factory`, `fem_executor`) and `rpc_server.py` wires them to GUI dispatch. `examples/` holds integration samples for ADK and LangChain. `assets/` stores README media; `uv build` output lands in gitignored `dist/` rather than core source.

The RPC contract version is doubled: `PROTOCOL_VERSION` in `src/freecad_mcp/version.py` and in `addon/FreeCADMCP/rpc_server/version.py` must stay equal. Bump both when a method or parameter is added, removed, or reshaped. New RPC methods also need a place in `access_policy.py` (`BLOCKED_METHODS` vs `SCOPED_METHODS`) and, when they touch the filesystem or run code, in `RESTRICTED_TOOLS` in `src/freecad_mcp/server.py`.

## Build, Test, and Development Commands
`uv sync` installs the pinned Python environment from `uv.lock`. `uv run freecad-mcp --help` verifies the CLI entrypoint; use `uv run freecad-mcp --host localhost --only-text-feedback` for a local MCP run against an existing FreeCAD RPC server. `uv run python -m compileall src addon` is the current fast validation pass for syntax issues. `uv build` creates the wheel and source distribution in `dist/`.

For addon testing, install `addon/FreeCADMCP` into your FreeCAD `Mod/` directory — `python3 scripts/install_addon.py` symlinks it for development (`--copy` for a real copy, `--mod-dir` for non-default paths, `--check` to compare the running server with the repository) — then restart FreeCAD, switch to the `MCP Addon` workbench, and start the RPC server from the `FreeCAD MCP` toolbar.

## Coding Style & Naming Conventions
Target Python 3.12, use 4-space indentation, and add type hints to new or modified code. Follow the existing split: MCP transport and CLI code in `src/`, FreeCAD GUI and RPC behavior in `addon/`. Use `snake_case` for modules, functions, and variables, `PascalCase` for classes, and keep command IDs consistent with existing strings such as `"Start_RPC_Server"`. Keep docstrings brief and move FreeCAD-specific side effects into small helper functions where practical.

## Testing Guidelines
The pytest suite in `tests/` covers the MCP interface, RPC handlers, concurrency, security, and FreeCAD behavior with test doubles. Run `uv run --locked pytest -q`. Native FreeCAD checks are opt-in through `FREECAD_TEST_COMMAND` (a JSON command array) and `FREECAD_TEST_CCX` (the CalculiX executable). For every change, run `uv run python -m compileall src addon` and perform a manual smoke test in FreeCAD for the affected workflow, such as local RPC, remote connections, auto-start, or headless mode. When adding pure-Python logic that can be tested outside FreeCAD, add `pytest` tests in `tests/` and name files `test_*.py`.

## Commit & Pull Request Guidelines
Recent history follows short, imperative Conventional Commit-style subjects such as `feat: ...`, `fix(addon): ...`, and `docs: ...`; continue that pattern. Keep each commit focused on one logical change. Pull requests should describe user-visible behavior, list validation steps, link the relevant issue, and include screenshots or GIFs for toolbar or UI changes.

## Security & Configuration Tips
Remote connections default to `localhost`; keep that default unless the feature explicitly requires broader access. Do not commit real tokens, local machine paths, or generated FreeCAD user settings from example `.env` files or desktop configuration snippets.
