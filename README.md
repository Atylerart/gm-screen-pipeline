# GM's Screen pipeline

All the code for the game / VFX pipeline, in one repository:

| Folder | What it is | Runs in |
|---|---|---|
| `gm_screen/` | **GM's Screen**, the asset, environment and shot tracker (PySide6 desktop app) and its installers | Windows, macOS |
| `gm_screen/gmscreen/ue_bridge/` | Unreal Editor bridge: Edit in Blender / Substance menus, level sync | Unreal Editor 5 |
| `blender/game_art_setup/` | **Game Art Setup** Blender add-on (assets, environments, Push to UE5, level sync) | Blender 5.3+ |
| `blender/game_art_setup/painter/` | Substance 3D Painter startup plugin (bake setup, export on save, push textures) | Painter 12 |
| `blender/shot_setup/` | **Shot Setup** Blender add-on (VFX shots and effects) | Blender 5.3+ |
| `docs/WALKTHROUGH.md` | How the code works, file by file | |

Project content (`.blend`, `.spp`, `.uasset`, textures) stays in **Plastic SCM**. This repo is only code.

Start with [docs/WALKTHROUGH.md](docs/WALKTHROUGH.md). User docs: [gm_screen/README.md](gm_screen/README.md),
[Game Art Setup](blender/game_art_setup/README.md), [Shot Setup](blender/shot_setup/README.md).

## Getting the installers
Every version is a [GitHub Release](../../releases) with `GMScreen-Setup-<version>.exe` (Windows) and
`GMScreen-<version>-mac-arm64.zip` (Apple Silicon) attached. They are built by CI from the tagged code.

## How work gets in
See [CONTRIBUTING.md](CONTRIBUTING.md): a branch per change, a pull request into `main`, CI must pass, then a version
tag makes a release.

## Running from source
```
cd gm_screen
python -m venv .venv && .venv/Scripts/activate      # macOS: source .venv/bin/activate
pip install -r requirements.txt
python gm_screen.py
```
Tests: `pip install pytest PySide6 && python -m pytest tests`
