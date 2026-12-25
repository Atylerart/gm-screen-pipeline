# Code walkthrough (2.0)

How the pipeline code works: the shared rules, how the programs talk to each other, two traces (the **Publish**
button and the **status dots**), and every file in one line.

1. [The big picture](#1-the-big-picture)
2. [gms_core: the rules every program shares](#2-gms_core-the-rules-every-program-shares)
3. [How the programs talk to each other](#3-how-the-programs-talk-to-each-other)
4. [Trace: the Publish button](#4-trace-the-publish-button)
5. [Trace: the status dots and placeholders](#5-trace-the-status-dots-and-placeholders)
6. [File by file](#6-file-by-file)
7. [Patterns you will see everywhere](#7-patterns-you-will-see-everywhere)

---

## 1. The big picture

There is no server and no database. The **project folder is the database**: every asset and environment is a folder
with a small JSON file in it. Every program reads and writes the same folders, and they are versioned in your
version control with the art.

```
Project root/
  .gmscreen/project.json        name, issue prefix, Unreal settings ("ue"), round-trip options
  .gmscreen/layout.json         folder and file names (optional; defaults in gms_core/layout.py ROLES)
  .gmscreen/users.json, notes/, issues/, activity/<user>.jsonl     the tracker
  blender_assets.cats.txt       Blender asset library catalogs (the project folder is the library)
  .pipeline/ue_cache/                                               generated (level sync)
  Ref/  Documents/  Story/                                          project-wide folders (made when first used)
  Characters/<Asset>/  Props/<Category>/<Asset>/  Materials/<Asset>/
      asset.json                tasks, statuses, assignees, priority, milestone, the last publish of each part
      <Asset>_Sculpt.blend      Sculpting (characters): the high-res sculpt Modeling bakes from
      <Asset>.blend             Modeling only (collections Blockout, High, EXPORT_SM_<Asset>/Low, Collision)
      <Asset>_Rig.blend         Rigging (skeletal assets): armature + a skinned copy of the model's Low mesh
      <Asset>_Tex.blend         Texturing: the model linked read-only (library override), its materials set here
                                (trim sheets stay linked; Painter's maps wired in); Publish sends the mesh with
                                these materials and every map. A Material asset's holds the material other assets
                                link with Load Trim Sheet (a trim sheet)
      <Asset>.spp               Painter project (Open in Painter from the Texturing file)
      Animations/<Asset>_Anim.blend                                  Animation (skeletal assets)
      Images/                   a 2D / UI asset's finished images (Props/UI/<Asset>; its only task is Images): Publish
                                imports each one into Unreal as T_<Asset>_<image>, no Blender or Painter
      Ref/                      reference images
      Export/                   what Unreal imports: SM_<Asset>.fbx, T_<Set>_BC.png ..., Anim/ (the publish)
      .local/Textures/  .local/Bake/                                 this person's Painter output, not shared
  Environments/<Env>/environment.json  <Asset>/  Ref/
      <Env>_Blockout.blend  <Env>_Layout.blend  <Env>_Dressing.blend  <Env>_Lighting.blend  <Env>_Polish.blend
                                one file per step, each with one collection named after the step (Blockout,
                                Layout, ...); later steps link the earlier ones in as read-only GUIDE_<Step>
                                (the Blockout guide as wireframe)
      .pipeline/level_sync_<TASK>.json                                last sync of each step file with its sublevel
```

Unreal mirrors this under the content root `/Game/<uproject name>`: `/Game/Elixir/Props/Prop/Crate/SM_Crate`.
Levels are the exception: `/Game/Elixir/Maps/<Env>/<Env>` is the environment's main level, and each step has a
sublevel next to it (`<Env>_Blockout`, `<Env>_Layout`, `<Env>_Dressing`, `<Env>_Lighting`, `<Env>_Polish`, always
loaded). Sync Level pairs `<Env>_<Step>.blend` with `<Env>_<Step>` both ways and only touches that sublevel's actors.

Tasks, in pipeline order (the asset type decides which it has; `gms_core/model.py` CATEGORIES): Concept (the Ref
folder), Sculpting (characters), Modeling, Texturing, Rigging and Animation (skeletal), Images (2D / UI assets), Implementation (in Unreal).
Previous step / Next step in Blender and GM's Screen walk this order, skipping omitted tasks (`model.next_step`). There are no version numbers in file names; version
control keeps the history, and checking `Export/` in is what shares a publish.

Four programs work on it, and GM's Screen ships the other three:

| Program | Code | Runs in |
|---|---|---|
| GM's Screen | `src/gm_screen.py`, `src/gmscreen/` | Python 3.13 + PySide6, its own runtime from the installer |
| Game Art Setup add-on | `src/blender_addon/game_art_setup/` | Blender 5.3 (`bpy`) |
| Painter plugin | `src/painter_plugin/pipeline_bridge.py` | Substance 3D Painter |
| Unreal bridge | `src/unreal_bridge/` | Unreal Editor 5 (`unreal`) |

The installer (or Settings > Integrations, or the first-run question on Mac) copies the add-on into every Blender
5.3+, the plugin into Painter's python folder and the bridge into `Documents/UnrealEngine/Python`
(`gmscreen/core/integrations.py`).

## 2. gms_core: the rules every program shares

`src/gms_core` is plain Python (standard library only), so every host can load it. There is **one copy** in the
repository. `tools/vendor.py` copies it into each program when it is built:

| Program | Copy |
|---|---|
| GM's Screen | `app/gms_core` (next to `gmscreen`) |
| Blender add-on | `game_art_setup/gms_core` |
| Unreal bridge | `gms_bridge/gms_core` |
| Painter plugin | `python/modules/gms_core` (installed by GM's Screen or by the add-on) |

Every import inside the package is relative (`from . import model`), so the copies never mix even when two load in
the same Python. Each program imports it its own way: the app `from gms_core import model`, the add-on
`from .gms_core import model`, the bridge `from .gms_core import ...`.

| Module | What it holds |
|---|---|
| `layout` | Every folder and file name (`ROLES`), read from `.gmscreen/layout.json`; `find_root()` |
| `project` | `project.json`, users, the per-user `settings.json` shared by all apps, the activity log |
| `model` | Categories, tasks, statuses, where an asset's folders and work files are, creating assets / environments |
| `publish` | The Publish button's work: export into `Export/`, validate, record it, import into Unreal; the status dots |
| `images` | 2D / UI assets: the Images folder, each image's Unreal texture name, copying them into `Export/` |
| `ue_paths` | Where assets and levels live in Unreal (Unreal mirrors Explorer: content root + disk path); linking the `.uproject`; Set up Unreal project |
| `structure` | Check structure: every mismatch between Explorer and Unreal, and the Unreal moves that fix it |
| `convert` | Convert existing files: scan loose art + Unreal content, plan rows, move files, Unreal moves, report |
| `ue_level` | Runs **inside** Unreal: create a level (save first, template / blank / copy fallbacks, Unreal's reason) |
| `unreal` | Talking to Unreal: remote execution, the command-line editor, imports, opening or creating levels |
| `ue_import` | The script that runs **inside** Unreal to import a mesh, textures, materials and animations |
| `apps` | Talking to Blender (command port, background jobs), Painter, Designer and GM's Screen |
| `levelsync` | Blender layout <-> Unreal level: unit and axis conversion, the three-way merge |
| `relayout` | Settings > Folder Layout: list the moves, move, rewrite paths |
| `util` | JSON files, times, per-user folders, starting programs |

**Rule of thumb:** a rule two programs need goes in `gms_core`, nowhere else.

## 3. How the programs talk to each other

```mermaid
flowchart LR
  GMS[GM's Screen] -- "UE remote execution" --> UE[Unreal Editor + gms_bridge]
  BL[Blender + add-on] -- "UE remote execution" --> UE
  PT[Painter + plugin] -- "UE remote execution" --> UE
  UE -- "TCP 127.0.0.1:60055 + user token" --> BL
  GMS -- "TCP 127.0.0.1:60055 + user token" --> BL
  BL -- "HTTP localhost:60041, or start Painter with a job file" --> PT
  UE -- "same, for Edit in Substance" --> PT
  GMS -- "blender -b + GMS_BLENDER_JOB" --> BGB[Background Blender]
  GMS & BL & PT & UE -- "read / write" --> FS[(Project folder)]
```

**Anything -> Unreal.** Unreal's Python plugin has *remote execution*: the editor answers a UDP ping and runs Python
sent over TCP. `unreal.run_in_editor(code)` finds the editor that has this project open, sends the code and reads
what it printed. Scripts answer with one line, `GMS_UE_RESULT {json}`. When no editor is open, `unreal.run_offline`
runs the same code in `UnrealEditor-Cmd -run=pythonscript` (no window); publishes use that.

**Unreal / GM's Screen -> Blender.** The add-on listens on 127.0.0.1:60055 (`apps.CommandServer`, started by
`server.py`). A message is one JSON line `{"token", "cmd"}`; the token is a secret in your app data folder, so only
your own programs can drive your Blender. The socket thread only queues commands; a Blender timer runs them on the
main thread (`bpy` is not thread-safe). `apps.blender_do(cmd, file)` tries the port and starts Blender with the
command when nobody answers.

**-> Painter.** Painter started with `--enable-remote-scripting` runs Python posted to `localhost:60041`. When it is
closed, `apps.launch_painter(job)` starts it with `PIPELINE_PAINTER_JOB=<painter_job.json>` and the plugin runs the
job on start (make the project from the bake meshes, or open the `.spp`).

**GM's Screen -> background Blender.** `apps.run_blender_job(cmd, file)` runs `blender -b` with the command in
`GMS_BLENDER_JOB`; the add-on's `jobs.run_job()` does it (new asset file, new environment file, publish export,
path remap) and
prints `GMS_RESULT {json}`.

**Everyone <-> the project folder.** Nobody tells GM's Screen about changes: it checks the folders every few seconds
on a background thread (`ui/scanner.py`) and redraws what changed. Every writer goes through `util.update_json()`
(read, change, write to a temp file, `os.replace`), so a reader never sees half a file.

## 4. Trace: the Publish button

There is one Publish button per part of an asset: **mesh** (Modeling / Rigging task), **textures** (Texturing),
**anims** (Animation). Environments have no Publish: their level is synced (Sync Level).

**In Blender** (GM's Screen panel > Publish), `publish.py`:
1. `GAS_OT_publish` asks for an optional comment, saves the file, then calls `export_open_file(asset_dir, part,
   Export/)` on the main thread: it checks the scene (export collection, applied scale, materials) and writes
   `SM_<Asset>.fbx` (or `Export/Anim/*.fbx`). While Low is empty and Blockout has meshes, it exports the Blockout
   meshes under the same name instead: a **placeholder**.
2. `gms_core.publish.publish(..., exporter=lambda *a: out)`:
   - validation errors: nothing is recorded, the message says why;
   - otherwise it removes files the last publish wrote and this one didn't, records `{time, user, source,
     fingerprint, files, placeholder, bounds, comment}` under `asset.json` `"publish"[part]`, writes a line in
     Activity, and warns when a final mesh is much bigger or smaller than its placeholder;
   - then `update_unreal()`: `import_params()` picks the files in `Export/`, `unreal.import_asset()` sends
     `ue_import.py` to the open editor (or the command-line editor), which reimports into the same Unreal path, so
     every level that placed the placeholder now shows the final mesh.
   - Characters: before `<Asset>_Rig.blend` exists, the model file publishes a static `SM_<Asset>` placeholder;
     after, the rig file publishes `SK_<Asset>` with its skeleton (Unreal can't swap static for skeletal in place, so
     what used the placeholder is repointed by hand). Update Mesh from Model brings later model changes into the rig
     file with the skin weights.

**In GM's Screen** (task row > Publish), `ui/actions.py publish_task()` runs the same `publish_task()` in a
background job, without an exporter: `publish.export_in_blender()` runs the add-on's `publish_export` job in
background Blender on the saved file.

**In Painter** (File > GM's Screen: Publish Textures), the plugin exports to `.local/Textures`, then
`publish_task(..., "TEX")` validates the texture sets (names, sizes) and copies them into `Export/`.

## 5. Trace: the status dots and placeholders

`publish.status(asset_dir, part)` answers one of four states, shown as a dot in GM's Screen (grid, table, task rows)
and in Blender's panel:

| Dot | State | Meaning |
|---|---|---|
| grey | `none` | never published |
| blue | `placeholder` | Unreal has the blockout under the final name |
| green | `current` | the source file is what was published |
| orange | `changed` | the source file changed since the last publish |

The check compares the source file (`<Asset>.blend`, `.spp`, `_Anim.blend`) with the fingerprint saved at publish:
size first, then the date, and only if the date moved, a SHA-1 of the content (cached per size + date). Syncing from
version control changes dates, not content, so a fresh sync stays green. GM's Screen computes it on its scan thread.

A Blender layout that links an asset links its `<Asset>.blend`: the Blockout collection while the asset is a
placeholder, its `EXPORT_` collection once Low has the final mesh (`assets.placed_collection`).

## 6. File by file

### gms_core (`src/gms_core/`)
See the table in section 2.

### GM's Screen (`src/gm_screen.py`, `src/gmscreen/`)
| File | What it does |
|---|---|
| `gm_screen.py` | Entry point: logging, crash and freeze logs, Windows handle fix, `GMS_SELFTEST` for CI, `--mcp` |
| `core/store.py` | The project in memory: scan snapshot, task writes, create, delete |
| `core/entity.py` | One asset or environment in memory: fields, tasks, work files, publish state |
| `core/tracker.py` | Notes, activity and Dev Tracker issues (mixed into Store) |
| `core/listing.py` | One directory listing per folder for fast scans on slow drives |
| `core/settings.py` | This computer's `settings.json`; saving merges only changed keys (keeps the plugins' keys) |
| `core/integrations.py` | Install / update / remove the add-on, Painter plugin and Unreal bridge (also the installer's CLI) |
| `core/jobs.py` | Background Blender work: first asset / environment file, path remap after a layout change |
| `core/drive.py` | Google Drive copy: the signed-in accounts, the path in Drive, what is copied and when |
| `core/setupcheck.py` | The setup check rows (your name, app paths, integrations, Unreal project) |
| `core/blendthumb.py` | Thumbnails read from `.blend` files without Blender |
| `mcp/server.py` | GM's Screen for Claude: the MCP protocol over stdin / stdout (`gm_screen.py --mcp`, no Qt) |
| `mcp/tools.py` | The tools Claude gets, each doing what a GM's Screen button does through `core/` and `gms_core` |
| `mcp/connect.py` | Connect to Claude: the server's entry in Claude Desktop's and Claude Code's settings |
| `ui/main_window.py` | The window: sidebar pages, opening a project, background reading, Show in GM's Screen |
| `ui/actions.py` | Tracker changes, Publish, create, delete (the window inherits it and the two below) |
| `ui/open_actions.py` | Opening a task in its app, Previous / Next step, first Blender files, levels and sublevels |
| `ui/project_actions.py` | Setup check, settings, folder layout changes, set up from a folder, Convert |
| `ui/drive_actions.py` | File > Link to Google Drive: pick the account, first copy, updates after changes |
| `ui/adopt.py` | The Convert and Check structure windows |
| `ui/browser.py` | Assets / Environments grid and table, filters, bulk status / assign / delete |
| `ui/detail.py` | The right-hand panel: task rows (status, assignee, Open, Publish, status dot), notes, info, activity |
| `ui/dashboard.py` | Dashboard and the Activity page |
| `ui/devtracker.py` | Dev Tracker: issues, list and board views |
| `ui/dialogs.py` | New Asset / Environment / Project, and the review list for folder moves |
| `ui/settings_dialog.py`, `ui/layout_page.py` | Settings: apps, integrations, project, folder layout, users |
| `ui/setup_dialog.py`, `ui/first_run.py` | Setup check window; Mac first-start install offer |
| `ui/scanner.py`, `ui/media.py` | Reading the project and thumbnails off the UI thread |
| `ui/notices.py`, `ui/widgets.py`, `ui/tips.py`, `ui/theme.py` | Notices and job tray, shared widgets, tooltips, colours |

### Game Art Setup (`src/blender_addon/game_art_setup/`)
| File | What it does |
|---|---|
| `__init__.py` | `bl_info`, registers the modules below |
| `common.py` | The open file's project / asset / environment / task, messages, helpers |
| `scene.py` | Collections, units, preview look, exporter, scale reference, reference images, environment scenes |
| `assets.py` | New Asset / Environment, refs, status |
| `refcopy.py` | Copying reference images in the background |
| `steps.py` | Task files (open or make: sculpt, rig, animation, environment steps with guides), Previous / Next step |
| `rig.py` | Update Mesh from Model (rig file; the Texturing file's materials are linked onto the copy) |
| `texturing.py` | UV Checker and Load Trim Sheet (model file); the Texturing file (made, trim sheet question, maps for Publish) |
| `linking.py` | Link Asset into an environment step file (into the step's own collection) |
| `breakdown.py` | Make Asset from Selection: blockout pieces become an environment asset, linked back in their place |
| `export.py` | FBX export of the export collection and of each action, with mesh and collision checks |
| `publish.py` | The Publish button, placeholders (Blockout while Low is empty), the open file's status dot |
| `painter.py` | Open in Painter (the existing project; bake meshes + job only for a new one), materials from Painter's textures |
| `server.py` | The command port and what Unreal / GM's Screen can ask (open, adopt, sync, library) |
| `levelsync_ops.py` | Sync Level: diff with the step's sublevel, review list, apply both ways |
| `levelsync_scene.py` | Sync Level, Blender side: reading the step file into items and applying changes to it |
| `library.py` | The project's Blender asset library: the project folder, one entry per mesh asset, in its model file until the textured mesh is published, then in its Texturing file (made with the asset, refreshed by Publish and on save) |
| `ui_presets.py` | Per-task editor layouts (Layout: the Asset Browser instead of the Timeline), applied the first time a task file opens |
| `jobs.py` | Background jobs for GM's Screen (`GMS_BLENDER_JOB`) |
| `panels.py` | The sidebar panels and preferences |

### Unreal bridge (`src/unreal_bridge/`)
`init_unreal.py` (Unreal runs it at start) loads `gms_bridge`: `menus.py` adds Edit in Blender / Edit Rig in Blender /
Edit in Substance / Edit Level in Blender / Show in GM's Screen to the editor menus.
`ops.py` answers remote calls (`ops.remote(name, params)`); the work is split by concern: `common.py` (messages,
selection, export), `edit.py` (the menu actions), `actors.py` (reading / writing level actors), `levels.py` (Sync
Level: main level, step sublevels, state and apply), `library.py` (asset checks, library manifest). `content.py` lists the Content and moves assets with Unreal's own rename (references
kept), then fixes up and deletes the redirectors and removes empty folders.

### Painter plugin (`src/painter_plugin/pipeline_bridge.py`)
Runs jobs (bake setup, open), exports textures on save to `.local/Textures`, and adds File > GM's Screen: Export
Textures and Publish Textures.

### Repository
`installer/` (Windows NSIS installer with its own Python, Mac app zip), `tools/vendor.py`, `tests/`,
`.github/workflows/` (tests and both installers on every PR; Release on a version), `CHANGELOG.md`.

## 7. Patterns you will see everywhere

- **Tagged result lines.** Code run in another process prints one `GMS_RESULT {json}` / `GMS_UE_RESULT {json}` line.
- **Atomic writes.** JSON through `util.write_json` / `update_json`.
- **Nothing slow on the UI thread.** GM's Screen: `self.jobs.run(title, fn(log, cancelled), on_done)`;
  Blender: worker threads for anything that waits, `bpy` only on the main thread.
- **Never block on a missing app.** No Unreal open: publishes use the command-line editor.
- **Plain words.** Every message says what happened and what to do; every control has a tooltip (`ui/tips.py`).
