# GM's Screen pipeline

The game art pipeline in one repository: **folder structure**, **round trip** between Blender, Substance 3D Painter
and Unreal Engine 5, **publishing**, and a tracker (Dashboard, Assets, Environments, Dev Tracker, Activity).

| Folder | What it is | Runs in |
|---|---|---|
| `src/gms_core/` | The shared rules: folders, tasks, publishing and its status, Unreal paths, level sync | every app below |
| `src/gmscreen/`, `src/gm_screen.py` | **GM's Screen**, the desktop app (PySide6) | Windows, macOS |
| `src/blender_addon/game_art_setup/` | **Game Art Setup** Blender add-on | Blender 5.3+ |
| `src/painter_plugin/` | Substance 3D Painter plugin (bake setup, export on save, Publish Textures) | Painter 12 |
| `src/unreal_bridge/` | Unreal Editor menus: Edit in Blender / Substance, Edit Level in Blender, asset library | Unreal Engine 5 |
| `installer/` | Windows installer and macOS app builders | CI |
| `tools/vendor.py` | Copies `gms_core` into each app at build time | |
| `tests/` | pytest: core rules, the app (Qt offscreen), the add-on in Blender 5.3 (bpy), the Unreal bridge | CI |

Project content (`.blend`, `.spp`, `.uasset`, textures) lives in your version control (Plastic), which you use
directly; GM's Screen has no version-control features. This repository is only code.

How the code works, file by file: [docs/WALKTHROUGH.md](docs/WALKTHROUGH.md). Changes: [CHANGELOG.md](CHANGELOG.md).

## Getting the installers
Every version is a [GitHub Release](../../releases) with `GMScreen-Setup-<version>.exe` (Windows) and
`GMScreen-<version>-mac-arm64.zip` (Apple Silicon). Every pull request's CI run also has them under Artifacts.

## GM's Screen for Claude
GM's Screen includes an MCP server, so Claude Desktop and Claude Code on your PC can work in your projects from any
chat ("what's left on the Harbor environment?", "set Crate's Modeling to Review", "publish everything I saved
today", "file a bug about the LOD import"). Turn it on with **Settings > Integrations > Connect to Claude** (the
Windows installer does it when "Connect to Claude" is ticked), then restart Claude Desktop. Claude asks before it
uses a tool unless you allow it. The server runs on your PC (`gm_screen.py --mcp`), so the claude.ai website and the
phone apps can't reach it. Tools: `src/gmscreen/mcp/tools.py`.

## Running from source
```
python -m venv .venv && .venv/Scripts/activate      # macOS: source .venv/bin/activate
pip install -r requirements.txt
python tools/vendor.py --integrations src/integrations   # the add-on / plugin / Unreal menus the app installs
python src/gm_screen.py
```
Tests: `pip install pytest -r requirements.txt && python -m pytest tests` (the Blender test runs when the `bpy`
module for Blender 5.3 is installed, and is skipped otherwise).
