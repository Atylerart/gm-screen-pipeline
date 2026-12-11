# Code walkthrough

This document explains how the pipeline code works. It covers what each file does, how the five programs talk to
each other, and a step-by-step trace of one button press, **Push to UE5**. The user-facing docs are in
`gm_screen/README.md` and the add-on READMEs. This one is about the code.

Contents
1. [The big picture](#1-the-big-picture)
2. [The rule files every program shares](#2-the-rule-files-every-program-shares)
3. [How the programs talk to each other](#3-how-the-programs-talk-to-each-other)
4. [Trace: Push to UE5, step by step](#4-trace-push-to-ue5-step-by-step)
5. [File by file](#5-file-by-file)
6. [Other flows in short](#6-other-flows-in-short)
7. [Patterns you will see everywhere](#7-patterns-you-will-see-everywhere)

---

## 1. The big picture

There is no server and no database. The **project folder is the database**: every asset, environment, shot and
effect is a folder with a small JSON file in it (`asset.json`, `environment.json`, `shot.json`, `effect.json`). Every
program reads and writes those same folders and files, and they are versioned in Plastic with the art.

```
Project root/
  .gmscreen/project.json        project type (game / vfx), name, Unreal content root, users
  .gmscreen/layout.json         Game folder and file names (optional; defaults in pipeline_core.DEFAULT_LAYOUT)
  .pipeline/BlenderAssetLibrary.blend
  Assets/<Category>/<Asset>/
      asset.json                tasks + statuses + assignees + what was exported where
      Ref/  MDL/<Asset>_MDL.blend  TEX/<Asset>.spp  Publish/MDL/...
      .local/Textures/T_<Set>_BC.png  .local/Export/SM_<Asset>.fbx   (per person, not checked in)
  Environments/<Env>/environment.json  Blockout/  Layout/  Assets/  Publish/  .pipeline/level_sync.json
```

Five programs work on it:

| Program | Code | Language / host |
|---|---|---|
| GM's Screen (the tracker app) | `gm_screen/` | Python 3.13 + PySide6 (Qt), its own runtime from the installer |
| Game Art Setup (Blender add-on) | `blender/game_art_setup/` | Python inside Blender 5.3 (`bpy`) |
| Shot Setup (Blender add-on) | `blender/shot_setup/` | Python inside Blender 5.3 |
| Painter plugin | `blender/game_art_setup/painter/pipeline_bridge.py` | Python inside Substance 3D Painter |
| Unreal bridge | `gm_screen/gmscreen/ue_bridge/` | Python inside Unreal Editor 5 (`unreal`) |

GM's Screen ships every other piece. Its installer (or Settings > Integrations, or the first-run dialog on Mac) copies
the add-ons into Blender, the plugin into Painter's startup folder and the bridge into
`Documents/UnrealEngine/Python`. The code for that is `gmscreen/core/integrations.py`.

## 2. The rule files every program shares

Six modules hold rules that must be identical everywhere. GM's Screen owns the originals, and
`gm_screen/tools/sync_shared.py` copies them out. A test and the installer build both fail if a copy differs.

| Module | Original | Copied to | What it holds |
|---|---|---|---|
| `pipeline_core.py` | `gmscreen/core/` | both add-ons, Unreal bridge | Folder layout (the `LAYOUT` roles, read from `.gmscreen/layout.json` by `use_layout` / `_ensure`), file names (`<Asset>_<TASK>`), categories, tasks, statuses, how to read/write the JSON files, shot codes |
| `roundtrip.py` | `gmscreen/core/` | Game Art Setup, Unreal bridge (and Painter as `gms_rt`) | Talking to the other apps: Unreal remote execution, the Blender command port, Painter remote scripting; where an asset lives in Unreal |
| `levelsync.py` | `gmscreen/core/` | Game Art Setup, Unreal bridge | Level sync data model, Blender<->Unreal unit and axis conversion, the three-way merge |
| `ue_import.py` | `gmscreen/scripts/` | Game Art Setup, Unreal bridge | The script that runs **inside Unreal** to import an asset (mesh, textures, materials, animations) |
| `publish.py` | `gmscreen/core/` | Game Art Setup, Unreal bridge (and Painter) | Where publishes live (`<asset>/Publish/<TASK>`), `publish.json`, writing a publish atomically, the publish state shown on tasks, which task a changed file belongs to |
| `plastic.py` | `gmscreen/core/` | Game Art Setup, Unreal bridge (and Painter) | Plastic's `cm`: workspace detection, checkout/lock owner, pending changes, check-in, changesets, the check-in trigger |

Why copies and not one shared install: each host (Blender, Unreal, Painter, the app) has its own Python and its own
import path, and a user can install any one of them alone. Copying keeps every piece self-contained. The cost is
the sync step, which `tools/sync_shared.py` and CI handle for you.

**Rule of thumb:** change a shared module only in `gm_screen/gmscreen/core/` (or `scripts/ue_import.py`), then run
`python gm_screen/tools/sync_shared.py`.

## 3. How the programs talk to each other

```mermaid
flowchart LR
  GMS[GM's Screen app] -- "UE remote execution (UDP discovery + TCP)" --> UE[Unreal Editor + gms_bridge]
  BL[Blender + Game Art Setup] -- "UE remote execution" --> UE
  PT[Painter + pipeline_bridge] -- "UE remote execution" --> UE
  UE -- "TCP 127.0.0.1:60055 + user token" --> BL
  GMS -- "TCP 127.0.0.1:60055 + user token" --> BL
  BL -- "HTTP localhost:60041 (Painter remote scripting)\nor start Painter with a job file" --> PT
  UE -- "same, for Edit in Substance" --> PT
  GMS -- "blender -b --python blender_setup.py job.json" --> BGB[Background Blender]
  GMS & BL & PT & UE -- "read/write" --> FS[(Project folder: asset.json, .blend, .spp, FBX)]
```

### 3.1 Anything -> Unreal: Python remote execution
Unreal's **Python Editor Script Plugin** has a built-in feature called *remote execution*. When it is on, the editor
answers a UDP multicast ping (239.0.0.1:6766) and then accepts Python code over a TCP connection, runs it, and sends
back what it printed. Unreal ships the client library as `remote_execution.py` inside the engine folder.

`roundtrip.load_remote_execution()` finds that file from the Unreal Editor path in Settings and imports it.
`roundtrip.run_in_ue(code)` pings, picks the editor that has *this* project open (it compares each editor's
`project_root` with the `.uproject` linked to the pipeline root), sends the code and collects the printed lines.

There are two styles of call:
- **Send a whole script.** `push_asset()` reads `ue_import.py`, swaps the placeholder `__PARAMS__` for a JSON
  object, and sends the full text. The script prints one line, `GMS_UE_RESULT {json}`, as its answer.
- **Call a bridge function.** `ue_call("level_state", {...})` sends a three-line stub that imports `gms_bridge.ops`
  (installed per user) and calls `ops.remote("level_state", params_json)`. That function looks the name up in its
  `FUNCS` table, runs it, and prints `GMS_UE_RESULT {json}` too.

`parse_result()` scans the printed output for that tag. This is the whole protocol: plain text in, a tagged JSON line out.

### 3.2 Unreal or GM's Screen -> Blender: the command port
Blender has no built-in remote control, so the Game Art Setup add-on opens one. `roundtrip.CommandServer` listens on
**127.0.0.1:60055**, on localhost only. Each message is one JSON line: `{"token": "...", "cmd": {...}}`.
- The **token** is a random secret stored in the user's app data folder (`roundtrip_token`). Only programs running
  as the same OS user can read it, so other users or machines can't drive your Blender.
- The server runs on a background thread but **never touches `bpy`** there, because Blender's API is not thread-safe.
  It only appends the command to a queue. `rt_blender._drain()` is a Blender timer on the main thread. Every 0.3 s it
  takes the queue and runs the commands, such as open this file, create a RIG, or start a level sync.
- Only one Blender can own the port. If a second Blender is started, its `bind()` fails and it simply doesn't listen.
- `roundtrip.blender_do(cmd, file)` is the sender. It tries the port first. If no Blender answers, it starts Blender
  with the file and passes the command as a startup job.

### 3.3 -> Painter: remote scripting or a job file
Painter started with `--enable-remote-scripting` runs JavaScript/Python posted to `http://localhost:60041/run.json`.
`roundtrip.painter_remote()` uses that when Painter is already open. When it isn't, `launch_painter(job)` starts it with
the environment variable `PIPELINE_PAINTER_JOB=<path to painter_job.json>`. The startup plugin `pipeline_bridge.py`
reads that file on start and runs the job: create the project from the low-poly FBX and bake, or just open the `.spp`.

### 3.4 GM's Screen -> background Blender
For **New Asset / New Environment / New Shot**, GM's Screen writes a small `job.json` and runs
`blender -b --python gmscreen/scripts/blender_setup.py -- job.json` (`jobs.run_blender_job`). The script imports
the add-on (installed, or the copy bundled with the app), builds the scene with the add-on's own functions, saves
`v001`, and prints `GMS_RESULT {json}`. The same "tagged last line" idea as Unreal.

### 3.5 Everyone <-> the project folder
The JSON files are the shared memory. Blender records exports and statuses in `asset.json`, and Painter writes
`TEX/.pipeline/last_export.json`, which Blender watches to reload textures. GM's Screen never gets told about any of
this. It re-reads the folders every 3 s on a background thread (`ui/scanner.py`) and updates the pages when something
changed. That is why every writer goes through `pipeline_core.update_json()`, which reads, changes and writes
atomically (write to a temp file, then `os.replace`), so a reader never sees half a file.

## 4. Trace: Push to UE5, step by step

The scenario: you are in Blender with `Crate_MDL_v003.blend` open and click **Pipeline > Unreal > Push to UE5**.
Unreal Editor is open with the game project.

**1. The button** (`blender/game_art_setup/rt_blender.py`, `GAS_OT_rt_push.execute`). It calls
`push_current(context, self.report)`.

**2. Work out what to push** (`push_current`).
- `G().current_asset()` finds the asset folder from the open file's path. It walks up until it finds `asset.json`.
  `current_task()` reads the task from the file name (`MDL`).
- A module-level flag `_push_state["busy"]` stops a second push from starting while one runs.
- If the file has unsaved changes it is saved, so the export matches what you see.
- MDL or RIG means push the mesh and textures. ANIM means push the animations.

**3. Export the FBX** (`blender/game_art_setup/__init__.py`, `GAS_OT_export_mesh`).
- Finds the `EXPORT_SM_Crate` collection, which the asset was created with, and its Blender 5 *collection exporter*.
  The exporter holds the FBX settings: path `Export/SM_Crate.fbx`, -Z forward, Y up, apply unit scale.
- Since 1.4.1, static meshes use "All Local" scale (`FBX_SCALE_NONE`), so centimetres are baked into the file. Files made
  before that are switched over here on their next export.
- `check_collision_names()` warns about `UCX_` collision meshes that don't match a render mesh.
- Runs the exporter, then records `"exports": {"mesh": {"file": "Export/SM_Crate.fbx", "time": ...}}` in
  `asset.json`.

**4. Hand the network part to a thread** (`run_async(work, done)`). Talking to Unreal can take seconds, and Blender's
UI would freeze if it waited. `work()` runs on a worker thread and must not touch `bpy`. A Blender timer polls the
thread every 0.25 s and calls `done()` back on the main thread.

**5. Was it changed in Unreal?** (`work`, first part). It calls the bridge function
`ue_call("asset_changed_since_import", {"paths": ["/Game/MyGame/Prop/Crate/SM_Crate"]})`. Inside Unreal,
`ops.asset_changed_since_import` compares the `.uasset` file's save time with the `gms.imported` tag that the last
import wrote. If Unreal saved it later, for example after an edit with Modeling Tools, you get a note that Blender's
version won.

**6. Build the parameters** (`roundtrip.push_asset` -> `build_push_params`). Everything Unreal needs, as one dict:
```json
{"asset": "Crate", "engine_name": "SM_Crate", "mesh_type": "static",
 "dest": "/Game/MyGame/Prop/Crate",            // asset_ue_dir: content root + category + asset
 "mesh": "D:/Proj/Assets/Prop/Crate/Export/SM_Crate.fbx",
 "textures": {"Crate": {"BC": ".../T_Crate_BC.png", "N": "...", "ORM": "..."}},
 "master_material": "/Game/MyGame/Materials/M_Master_Standard",
 "asset_tag": "Assets/Prop/Crate", "project": "MyGame", "skeleton": "", ...}
```
`dest` comes from `asset.json` if the asset was adopted from Unreal (`"ue": {"mesh": ...}`), so pushes go back to the
original path. Otherwise it follows the UE style guide, one folder per asset.

**7. Send the import script** (`push_asset`). Reads `ue_import.py`, replaces `__PARAMS__` with that JSON, and calls
`run_in_ue(code, uproject)`, which does the UDP ping, picks the right editor, and sends over TCP (section 3.1).

**8. Inside Unreal** (`ue_import.py`, `main()`). This runs in the editor's Python:
- `import_textures()`: imports each `T_*` file into `dest`. Normal maps get Normalmap compression and ORM gets Masks,
  both with sRGB off.
- The mesh: `run_task()` builds an `AssetImportTask` with `replace_existing=True`. Replacing the asset in place
  instead of deleting and re-creating it is what keeps every level and Blueprint reference intact. `LegacyFbx` turns
  Unreal's newer Interchange FBX importer off for the duration, because the options set here
  (`fbx_options()`) belong to the classic importer. For skeletal meshes it reuses `SKEL_Crate` if it exists and
  renames a newly made skeleton and physics asset to `SKEL_` / `PHYS_`.
- `tag()`: writes metadata on the asset (`gms.asset`, `gms.root`, `gms.imported`). Later this is how Edit in Blender
  finds the asset folder, and how step 5 knows when it was last imported.
- `master_material()` creates `M_Master_Standard` once per project. `material_instances()` makes `MI_<Set>` per texture
  set, or only updates the texture slots of an existing one, so tints and tiling set in Unreal survive.
  `assign_materials()` puts each instance on the mesh slot with the same name.
- Animations, if any, go to `Animations/`, or to the adopted original path, on the asset's skeleton.
- Finally it prints `GMS_UE_RESULT {"ok": true, "log": [...]}`. Any exception is caught and printed as
  `{"ok": false, "error": ..., "trace": ...}`, so the sender always gets an answer.

**9. Back in Blender.** `parse_result()` pulls the JSON out of the printed lines. On success
`pc.record_export(asset_dir, "ue", {...})` writes the push into `asset.json`. `done()` runs on the main thread and shows
a popup ("Crate is updated in Unreal") with the last log lines, or the error.

**10. GM's Screen notices.** Within about 3 s the scanner sees that `asset.json` changed, re-reads that one asset, and
the asset's detail panel shows the new export time. Nothing called it. It just watches the folder.

**Push on Save** is the same path. `on_save_post` is a Blender save handler. If the scene's `gms_push_on_save` is on,
it schedules `push_current(..., quiet=True)` 0.3 s later. It doesn't run right away because Blender is still finishing
the save.

**Push from GM's Screen** (the app's Push button) uses its own copy of the same steps in `gmscreen/core/ue.py`
(`push_entity`), which builds the same parameters and sends the same `ue_import.py`.

## 5. File by file

### GM's Screen (`gm_screen/`)
| File | Job |
|---|---|
| `gm_screen.py` | Entry point. Sets up logging (file in the user's log folder), error dialogs for uncaught exceptions, a watchdog that logs every thread's stack if the window hangs for 10 s, then opens `MainWindow`. `GMS_SELFTEST=<png>` takes a screenshot and quits, which CI uses. |
| `gmscreen/core/constants.py` | `APP_VERSION` and app-wide constants. |
| `gmscreen/core/pipeline_core.py` | Shared rules (section 2). The original. |
| `gmscreen/core/project.py` | The storage layer. `Project` is one open project. Everything the UI reads or writes goes through it. `Entity` is one asset or environment, and `Snapshot` is a complete read of the project, built on a worker thread and then swapped in on the UI thread. `Recorder` writes the activity log. |
| `gmscreen/core/shots.py` | The VFX model: shots -> effects -> tasks, task status worked out from which files exist, track and ref info. |
| `gmscreen/core/settings.py` | Per-machine settings (app paths, the `.uproject` path) in the user's app data folder, not the project. Finds Blender, Painter, Designer, Unreal and Nuke in default install locations. |
| `gmscreen/core/util.py` | Small helpers: JSON read/write, directory listing with a cache key, app data and log folders, the `.app` handling on Mac, `process_running`. |
| `gmscreen/core/launch.py` | Opens a file in the right app (`.blend` in Blender, `.spp` in Painter, `.sbs` in Designer). Plastic `cm checkout`. |
| `gmscreen/core/jobs.py` | Long work run from worker threads: background Blender jobs (section 3.4), copying refs and sources, writing a starting Nuke comp script. |
| `gmscreen/core/ue.py` | Unreal from the app: Push to UE5 (`push_entity`), and opening or creating an environment's level (in the open editor, or offline with `-run=pythonscript`). |
| `gmscreen/core/roundtrip.py` | Shared round-trip helpers (section 3). The original. |
| `gmscreen/core/levelsync.py` | Shared level-sync model. The original. Transforms: Blender is metres, right-handed and Z up. Unreal is centimetres, left-handed and Z up, so position (x, y, z) becomes (x, -y, z) x 100 and rotations are mirrored. `merge()` is a three-way merge: last synced state vs Blender vs Unreal. |
| `gmscreen/core/integrations.py` | Installs, updates and removes the add-ons, the Painter plugin and modules, and the Unreal bridge. It finds every Blender 5.3+, copies the add-ons and enables them with a background Blender. Used by the installer, Settings and the Mac first-run dialog. |
| `gmscreen/core/media.py`, `blendthumb.py` | Movie frames and info via PyAV, and the preview image stored inside a `.blend`, read without Blender. |
| `gmscreen/core/upgrade.py` | Folder layout changes: `detect`/`plan`/`apply` upgrade a 1.0-1.5 project to layout 2; `plan_layout_change`/`apply_layout_change` move files when `layout.json` changes. Plastic moves, `.blend` link remap, one check-in. |
| `gmscreen/core/plastic.py` | Shared `cm` wrapper: status, checkout, check-in (`checkin_keep_lock`), history, incoming, the automatic tracker check-in (`checkin_tracker`). |
| `gmscreen/core/setupcheck.py` | Setup check rows (name, apps, add-ons, Unreal project, Plastic, trigger, lock rules), each with a fix id. |
| `gmscreen/scripts/blender_setup.py` | Runs inside background Blender to build new work files. |
| `gmscreen/scripts/blender_enable_addon.py` | Runs inside background Blender to enable the add-ons and save preferences. |
| `gmscreen/scripts/ue_import.py` | Runs inside Unreal to import an asset (section 4, step 8). The original. |
| `gmscreen/ue_bridge/init_unreal.py` | Unreal runs every `init_unreal.py` on its Python path at start. This one loads `gms_bridge`. |
| `gmscreen/ue_bridge/gms_bridge/__init__.py` | `startup()` registers the menus. `BRIDGE_VERSION`. |
| `gmscreen/ue_bridge/gms_bridge/menus.py` | Adds the Content Browser, viewport, Outliner and main menu entries (ToolMenus). |
| `gmscreen/ue_bridge/gms_bridge/ops.py` | Everything that runs inside Unreal: Edit in Blender / Substance, adopting non-pipeline assets, reading and writing actors for level sync, bounds checks, the asset library manifest. `remote()` and `FUNCS` are the entry points for `ue_call`. |
| `gmscreen/ui/main_window.py` | The window: page switcher, menus, project open/new, the scanner and 3 s poll timer, and wiring actions (open, push, status changes) to `Project`. |
| `gmscreen/ui/scanner.py` | The background reader thread (section 3.5). |
| `gmscreen/ui/media.py` | The background thumbnail loader with a disk cache. |
| `gmscreen/ui/dashboard.py`, `browser.py`, `detail.py`, `devtracker.py`, `shots.py` | The pages: dashboard, asset/environment grid and table, right-hand detail panel, code issues (list and kanban), VFX shots. |
| `gmscreen/ui/dialogs.py`, `settings_dialog.py`, `first_run.py` | New asset, environment, project and shot dialogs (each shows a review of what will be written), Settings, Mac first-run. |
| `gmscreen/ui/widgets.py`, `theme.py` | Shared widgets (status pills, status tooltips and legend, filter memory, thumbnails) and the dark theme. |
| `gmscreen/ui/notices.py` | The notice bar (messages with action buttons) and the job tray (background jobs with progress, log and cancel). |
| `gmscreen/ui/teamsync.py` | Every 2 minutes on a worker thread: checks in tracker data (`[GMS tracker]`) and counts incoming changesets for the toolbar badge. |
| `gmscreen/ui/tips.py` | Tooltip registry: fills in a tooltip for any control that has none, keyed by its text, placeholder or form label (app-wide event filter). |
| `gmscreen/ui/layout_page.py`, `upgrade_dialog.py`, `setup_dialog.py` | Settings > Folder Layout, the move review dialog (upgrade and layout change), the Setup check dialog. |
| `gmscreen/core/publisher.py` | Automatic publishing: the Plastic trigger entry (`trigger_main`), the queue and the one-per-computer worker (`worker_main`), catch-up of missed check-ins, `publish_task` (export -> validate -> publish -> Unreal -> check in), the Unreal step from the publish (`update_unreal`, open editor or `UnrealEditor-Cmd`), restoring your Unreal after undone live edits. |
| `gmscreen/scripts/blender_publish.py` | Runs inside background Blender on a checked-in work file: exports the publish files into a staging folder and validates them. |
| `gmscreen/ui/publishing.py` | Runs catch-up, the queue and live restore every minute on a worker thread while a Game project in a Plastic workspace is open. |
| `tools/sync_shared.py` | Copies the shared modules out (section 2). |
| `installer/build_installer.py` | Builds the Windows installer. It downloads a pinned Python 3.13 and pinned wheels (SHA-256 checked), trims Qt to what is used, checks every DLL import, precompiles, and runs NSIS on `gmscreen.nsi`. |
| `installer/gmscreen.nsi` | NSIS installer script: per-user install, shortcuts, optional Blender, Painter and Unreal integration, uninstaller. |
| `installer/launcher/` | `GMScreen.exe`, a tiny C program that starts the bundled Python on `app\gm_screen.py`, so Windows shows "GM's Screen" and not "python". |
| `installer/mac/build_mac.py`, `macho.py`, `launcher.c` | Builds `GMScreen.app` for Apple Silicon: conda-forge Python, PySide6 thinned to arm64, and a C launcher (built with zig) that loads `libpython`. |

### Game Art Setup (`blender/game_art_setup/`)
| File | Job |
|---|---|
| `__init__.py` | The add-on: the sidebar **Pipeline** panel (team info, other tasks, Show in GM's Screen), New Asset / New Environment, statuses, export collections and FBX settings (`export_fbx_collection`, `GAS_OT_export_mesh`, `GAS_OT_export_anims`), Send to Painter, texture reload, background ref copy. |
| `rt_blender.py` | The round trip inside Blender: the command server and `_drain`, Push to UE5 and Push on Save, adopting Unreal assets, Sync Level with UE5 (gather Blender objects, `ue_call("level_state")`, `levelsync.merge`, review list, apply both ways), the asset library build. |
| `publish_blender.py` | Publishing inside Blender: Plastic lock on open (read-only notice), Check In (keeps the lock), linking publishes, swapping your own edited assets in your layouts (save writes the publish path back), the panel's publish line. |
| `pipeline_core.py`, `roundtrip.py`, `levelsync.py`, `ue_import.py`, `publish.py`, `plastic.py` | Shared copies. Don't edit them here. |
| `painter/pipeline_bridge.py` | The Painter startup plugin (section 3.3). Creates and bakes projects, exports `T_*` on save, and pushes textures to Unreal. Painter locks the project during save events, so every handler schedules its work for later (`_later`) and retries while the project is locked. |

### Shot Setup (`blender/shot_setup/`)
| File | Job |
|---|---|
| `__init__.py` | The VFX add-on: pick a source folder, read the `SHOT####` code, create the shot and effect folders and JSON, save the first task file (`_v001`; VFX keeps versions), import the camera track (Alembic, FBX or USD) with the ref movie as camera background. |
| `pipeline_core.py` | Shared copy. |

### Repository
| Path | Job |
|---|---|
| `tests/` | Pytest checks: shared copies in sync, every file compiles, versions agree with the READMEs and CHANGELOG, naming rules, transform round trip, merge. |
| `.github/workflows/ci.yml` | On every PR and push to `main`: run `build.yml`. |
| `.github/workflows/build.yml` | Tests, then the Windows installer (on a Windows runner, installed silently and started once) and the Mac app (on an Apple Silicon runner, started once). The built files are kept as run artifacts. |
| `.github/workflows/release.yml` | On a `v*` tag: the same build, then a GitHub Release with both files and the CHANGELOG section. |

## 6. Other flows in short

- **Edit in Blender (from Unreal).** `menus.py` entry -> `ops.edit_in_blender()` reads the asset's `gms.asset` tag ->
  finds the folder -> `roundtrip.blender_do({"op": "open", ...}, latest MDL)` -> the port (or a new Blender) -> `_drain`
  opens the file. A mesh with no tag is *adopted*. Unreal exports it as FBX (`adopt_payload`), and Blender asks for a
  name and category and creates the asset.
- **Edit in Substance (from Unreal).** `ops.edit_in_substance()` -> the `.spp` exists? Write an `open` job and use
  Painter remote or start Painter. If not, Blender exports low/high in the background, then Painter creates and bakes.
- **Painter Ctrl+S.** `pipeline_bridge` exports `T_*` and writes `last_export.json`, so Blender reloads the textures.
  Then `gms_rt.push_asset(..., what=("textures",))` sends the same `ue_import.py` with only textures.
- **Sync Level with UE5.** Blender gathers each object as an item (`gms_id`, transform, mesh ref, light, camera,
  folder). `ue_call("level_state")` returns Unreal's items. `levelsync.merge(base, blender, ue)` compares both with
  the last synced state in `.pipeline/level_sync.json` and lists adds, moves, changes, deletes and conflicts. You untick
  what you don't want. Blender applies its side, and `ue_call("level_apply", ops)` applies Unreal's and saves the level.
  Then `level_verify` compares world bounds, and the new base is saved.
- **New Asset (in GM's Screen).** `dialogs.py` shows the review -> `pipeline_core.create_asset_folders` -> copy refs ->
  `jobs.build_asset_scene` runs background Blender with `blender_setup.py` -> `MDL/<Asset>_MDL.blend`.
- **Show in GM's Screen (from Unreal or Blender).** `roundtrip.show_in_gmscreen(path)` writes
  `%APPDATA%\GMScreen\show_request.json`; if `app_alive.json` is older than a few seconds it starts GM's Screen with the
  command stored there. GM's Screen's poll (`main_window._alive`) refreshes `app_alive.json`, takes the request and
  selects the item.

- **Check-in -> publish.** Plastic runs `GMScreen --publish-trigger` (`gm_screen.py` -> `publisher.trigger_main`):
  the changeset goes into `%APPDATA%\GMScreen\publish_queue.json` and a detached `--publish-worker` starts. The worker
  takes the lock file, asks `cm diff cs:N` which files changed, maps each to (asset, task) with `publish.task_of_path`,
  and for each runs `publish_task`: background Blender with `blender_publish.py` (or the TEX export folder) ->
  validation -> `publish.create` (build in `.gms_new_<TASK>`, swap in) -> `update_unreal` (checkout `.uasset`s,
  `ue_import.py` with the publish's files) -> `plastic.checkin` with a `[GMS publish]` comment, which the trigger
  ignores.

## 7. Patterns you will see everywhere

- **Never block a UI thread.** Qt: work goes to `threading.Thread` or the scanner, and results come back through Qt
  signals. Blender: `run_async` plus `bpy.app.timers`. Painter: `_later`. Every app stays responsive while files or
  networks are slow (see the 1.2.1 changelog entry for why this matters on Google Drive).
- **Tagged result lines.** Code sent to another process prints one `GMS_..._RESULT {json}` line, and the sender looks
  for it. Errors are caught and returned the same way, never raised across the boundary.
- **Review before write.** Every action that creates files first shows exactly what it will write.
- **Atomic JSON writes** (`write_json`: temp file + `os.replace`) and **read-modify-write through a function**
  (`update_json(path, fn)`), so two programs writing the same `asset.json` don't lose each other's fields. Unknown
  fields are always kept.
- **Same path, replace in place.** Unreal imports use `replace_existing`, never delete and re-create, so references
  survive.
- **One work file per task (Game), history in Plastic.** VFX keeps `_v001`, `_v002`... (`pipeline_core.next_version_path`).
- **Names come from the layout.** Never write `"MDL"` or `"Publish"` in a path: use `pc.task_dir`, `pc.PUBLISH_DIR`,
  `pc.asset_dir_for` and friends, which follow the project's `layout.json`.
