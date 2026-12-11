# Game Art Setup (Blender 5.3 add-on) v1.5.0

v1.5.0 (with GM's Screen 1.6.0, pipeline_core CORE_VERSION 4): new folder layout (`Assets/<Cat>/<Asset>/{Ref,MDL,TEX,RIG,ANIM,Publish}`, environment assets in `Environments/<Env>/Assets`, `.pipeline/BlenderAssetLibrary.blend`, personal exports in `.local`), read from the project's `.gmscreen/layout.json`, so a project can rename any folder. One work file per task (`MDL/<Asset>_MDL.blend`; Version Up is gone, Plastic keeps history). The panel shows the task's status, assignee and latest note, has Check In (keeps your lock), Open/Create for the other tasks, and Show in GM's Screen; the Unreal box is a collapsed sub-panel ("Push to Unreal Now"). The panel only shows in Game projects. The Painter path comes from GM's Screen (the add-on preference is now an override, empty by default). Every property has a tooltip. GM's Screen can open files in this running Blender (command port 60055).

v1.4.0 (with GM's Screen 1.5.0): publishing. Link Asset and the asset library link the asset's published file (`<asset>/Publish/MDL` or `RIG`), falling back to the work file before the first publish. Opening a work file in a Plastic workspace checks it out (the lock); if someone else has it, the panel says "Read only: locked by <name>" and nothing is pushed. "Live in Unreal" (was Push on Save) is on by default and only updates your own Unreal; in your own layouts, assets you are editing show from your work file, while the saved layout keeps the publish path. The panel shows the task's publish state. The publish itself runs in GM's Screen after a check-in. New files: `publish_blender.py`, shared copies `publish.py`, `plastic.py`.

v1.3.1 (with GM's Screen 1.4.1): Sync Level positions follow Scene > Units > Unit Scale. UE5 static mesh exports bake centimetres into the FBX (All Local) instead of FBX All, so Unreal imports them at the right size with either importer; existing MDL files switch on their next export. After a sync, Unreal compares every mesh actor's bounds with Blender's and the sync reports any that are off, with a likely cause and `<Env>/.pipeline/level_sync_report.json`.

v1.3.0 (with GM's Screen 1.4.0): round trip with Unreal Engine 5 and Substance Painter. New sidebar box **Pipeline > Unreal**: Push to Unreal (asset, textures, materials, anims back to the same UE paths), Push on save toggle, Sync Level with Unreal (environment files: review list of every change in either direction, then apply both ways), and Sync Asset Library (the project's Blender asset library, `AssetLibrary/<Project>_Library.blend`, mirrors the UE content browser folders as catalogs). Blender listens on 127.0.0.1:60055 for Unreal's "Edit in Blender" (per-user token). New files: `rt_blender.py`, plus shared copies `roundtrip.py`, `levelsync.py`, `ue_import.py` (GM's Screen owns them). Painter plugin 1.2.0 pushes textures to Unreal after each export on save, and opens .spp files for Unreal's "Edit in Substance". Full rules: GM's Screen README, section "Round trip".

v1.2.0 (with GM's Screen 1.3.0, pipeline_core CORE_VERSION 3): environments have five tasks instead of one Layout status. **Blockout** and **Layout** are Blender files; **Set Dressing**, **Lighting** and **Polish** are done in Unreal (GM's Screen opens the environment's level). New Environment now saves the open scene as `Blockout/<Env>_Blockout.blend`. A new Layout file links the latest Blockout as a wireframe guide that follows the Blockout file. The environment box in the panel shows every task with its status menu and an Open/New button for the other Blender task. Old environments (Layout only) keep their Layout file and status; the file is rewritten in the new form the next time a status or file is recorded.

v1.1.3: ships the shared pipeline rules from GM's Screen 1.2.0 (pipeline_core CORE_VERSION 2, which adds the VFX shot rules used by the Shot Setup add-on). Nothing changes for game assets: same folders, names, statuses and asset.json.

v1.1.2: the default Painter startup folder now follows a redirected Documents folder (OneDrive), the same way Painter finds it, so no manual path is needed there. The GM's Screen installer installs and updates this add-on and the Painter plugin.

v1.1.1: fixes the Painter error "ProjectError: The project is locked" when textures are exported on save. Painter keeps the project locked while its save events run, so the Painter plugin (pipeline_bridge 1.1.1) now runs the export after the save finishes, and retries every 0.5 s for up to 30 s while the project is still locked or busy. The save after a bake and the bake setup are deferred the same way. Painter's log shows `[Pipeline] Pipeline bridge 1.1.1 loaded` at startup.

v1.1: built on `pipeline_core.py`, the shared rules owned by GM's Screen (this folder holds a copy of it: update both together). The 8 shared statuses are available. Environment Layout files have a status and are recorded on Version Up. A Painter export records the TEX task in asset.json. Fields that GM's Screen adds (assignee, description, tags) are kept.

Sidebar > **Pipeline** > **Game Art Setup**. Folder and file rules follow the plan agreed in the project thread.

## Install
1. Easiest: run the GM's Screen installer (`GMScreen-Setup-<version>.exe`) and keep **Blender add-on** and **Substance 3D Painter plugin** ticked. It copies this add-on into every Blender 5.3+ on the PC and enables it, and copies the Painter plugin. GM's Screen > Settings > Integrations repeats this later, for example after you install a new Blender.
   Manual: Blender > Edit > Preferences > Add-ons > Install from Disk > `game_art_setup.zip`.
2. In the add-on preferences, check:
   - **Painter executable**: default `C:\Program Files\Adobe\Adobe Substance 3D Painter\Adobe Substance 3D Painter.exe`
   - **Painter startup plugins folder**: leave empty for `Documents\Adobe\Adobe Substance 3D Painter\python\startup` (a redirected/OneDrive Documents folder is found automatically).
   - **Mannequin**: an FBX of SKM_Manny exported from UE5. If empty, a 1.8 m proxy box is used.
   - **Default engine**: UE5. **Preview look**: ACES 1.3.
3. The Painter plugin (`painter/pipeline_bridge.py`) is copied into Painter's startup folder automatically on the first **Send to Painter**. Restart Painter once if it was already open.

## Buttons
| Button | What it does |
|---|---|
| New Asset | Asks for destination (Assets or an environment's Assets folder), category, name, static/skeletal, texture size, approx height and an optional ref folder. After the review popup it creates the folders and `asset.json`, sets up the open scene and saves `MDL/<Asset>_MDL_v001.blend`. It then copies refs in the background (Esc cancels) and loads them as image planes. |
| New Environment | Creates `Environments/<Env>/` with Ref, Blockout, Layout, Assets and Publish folders, writes `environment.json` with the five tasks, and saves the open scene as `Blockout/<Env>_Blockout_v001.blend` (metric units, preview look, scale reference, a `Blockout` collection). Blockout is set to In Progress. |
| Environment tasks | (environment files) One row per task: Blockout, Layout, Set Dressing, Lighting, Polish, each with its status menu. The row of the other Blender task has **Open** (its latest file) or **New** (its first file). Unsaved changes are saved first, after a confirm. A new Layout file gets `Library_Instances` and `Unique_Instances` collections, and a `Blockout_Guide` collection that links the `Blockout` collection of the latest Blockout file: wireframe, not selectable, not rendered, and it updates when the Blockout file is saved. Set Dressing, Lighting and Polish have no Blender file: GM's Screen opens them in Unreal. |
| Update Blockout Guide | (Layout file) Points the guide at the Blockout file (or its publish) again, e.g. after it was renamed. |
| Link Asset | (environment files) Search list of library and unique assets. Links the asset's `EXPORT_` collection from the latest RIG (skeletal) or MDL file as an instance at the 3D cursor. |
| Status menus | Set each task's status in `asset.json` (or in `environment.json` for an environment's tasks): Not Started, Ready, In Progress, Review, Retake, Approved, On Hold or Omitted. |
| Check In | Checks in this task's files to Plastic with your comment and keeps the file checked out to you. The check-in triggers the publish. |
| Show in GM's Screen | Brings GM's Screen forward on this asset or environment (starts it if needed). |
| Reload Refs | Adds any new images from `Ref`. Images already loaded are left where you moved them. |
| Send to Painter | Saves the file and exports `Low` (triangulated) and `High` to `TEX/Bake/`, then writes `TEX/.pipeline/painter_job.json`. It hands the job to a running Painter, or launches Painter. Painter creates the project (DirectX normals, texture size from asset.json), bakes high to low matched by `_low`/`_high` names, and saves `TEX/<Asset>.spp`. If the .spp already exists, Painter reopens it, reloads the mesh (strokes kept) and re-bakes. |
| (in Painter) Ctrl+S | Saving the project exports `T_<Set>_BC/_N/_ORM` (+`_E` if the set has Emissive) to `<asset>/.local/Textures` (per person). File > **Pipeline: Export Textures** does the same on demand. |
| Build Materials | Builds one UE5-matching material per texture set from `<asset>/.local/Textures`: BC sRGB, ORM Non-Color split (G roughness, B metallic, R AO unwired), and N Non-Color with green flipped (DirectX to OpenGL). |
| Live Textures | When on (switched on by Send to Painter), Blender checks every 2 s, reloads changed textures and builds materials for new texture sets. |
| Look | View transform. ACES 1.3 is the default because UE5's default tonemapper is ACES-based. Exposure, lighting and UE auto-exposure still differ, so turn auto-exposure off in UE when comparing. |
| Engine / Export Mesh | The `EXPORT_SM_<Asset>` (or `SK_`) collection has a Blender Collection Exporter, so File > Export > Export All Collections works without the add-on. Presets: UE5 (FBX, FBX All, -Z/Y), Unity (FBX Units Scale) and Godot (.glb). Output goes to `Export/`. Export Mesh also warns about UCX_ names that match no mesh. |
| New RIG File | Copies the MDL file to `RIG/<Asset>_RIG.blend`, renames the export collection to `EXPORT_SK_<Asset>` and adds a `Rig` collection. Name the armature object `Armature` (avoids an extra root bone in UE). |
| New ANIM File | New file that links the latest RIG's export collection as an editable library override. Rig fixes flow into animation files. |
| Push to Unreal | (Unreal box) Exports and imports the asset into the linked UE project: mesh, textures and material instances, or the animations in an ANIM file. Reimports in place, so level references stay intact. Adopted UE assets go back to their original paths. |
| Push on save | (Unreal box) Pushes after each Ctrl+S of this file. |
| Sync Level with Unreal | (Blockout or Layout file) Reads the environment's level, compares both sides with the last sync per object (transform, parent, folder, mesh, light/camera settings, geometry), and shows a review list. Ticked rows are applied to Blender and Unreal; conflicts default to Blender's side. Deletes are unticked by default. Unreal-only actors (Blueprints, effects) come in as locked proxies. |
| Sync Asset Library | Rebuilds the project's Blender asset library from the UE content browser (one linked asset per static/skeletal mesh, catalogs = UE folders, rendered previews). It also runs in the background when Unreal's "Sync Blender Asset Library" is used. |
| Export Animations | One FBX per action: `.local/Export/Anim/AS_<Asset>_<Action>.fbx` (or the action name if it already starts with `AS_`). Armature only, baked, no leaf bones, deform bones only. In UE, import onto the existing `SKEL_`. |

## Naming
- Asset names: start with a letter, then letters, digits and `_` (e.g. `Crate_Wood_A`). No engine prefix on source files.
- Model file: put meshes in `Low` as `<Part>_low` and in `High` as `<Part>_high`. Painter's bake matching is case sensitive.
- Collision: `UCX_<low mesh name>_00` in `Collision`, e.g. `UCX_Crate_low_00`.
- Material = Painter texture set = texture name: material `Crate_Wood_A` gives `T_Crate_Wood_A_BC.png`. A placeholder material with the asset name is created in each MDL file and assigned to any unassigned low mesh on Send to Painter.
- Reference images: `_front`, `_back`, `_left`, `_right` (`_side` = right), `_top` and `_bottom`, separated by `_`, `-`, space or `.`. Matching is case-insensitive. These become axis-aligned planes behind the model, scaled to the approx height. Every other image goes in a grid. All refs are visible in every view, drawn behind geometry, and never rendered or exported.

## Folder layout
```
<Project>/Assets/<Category>/<Asset>/
  asset.json
  Ref/  MDL/  TEX/{Bake,.pipeline[,Designer]}  [RIG/ ANIM/]  Publish/<TASK>/  .local/{Export[/Anim],Textures}
<Project>/Environments/<Env>/
  environment.json  Ref/  Blockout/  Layout/  Assets/<Asset>/...  Publish/
<Project>/.pipeline/BlenderAssetLibrary.blend
```
These are the default names. A project can rename them in GM's Screen (Settings > Folder Layout, stored in
`.gmscreen/layout.json`); the add-on reads that file. `.local` is per person and not checked in.
Categories: Character, Weapon, Vehicle, Prop, Foliage, Rock, Architecture, ModularKit, Terrain, Decal, Material, VFXMesh, Lighting. Decal, Material and Lighting get folders and `asset.json` only, with no model file. Material assets get `TEX/Designer/` for `.sbs` and `.sbsar`. Add `<Project>/Library/Material` as a Painter shelf path to use published .sbsar files directly.

## asset.json (for external tools, e.g. GM's Screen)
Find assets with `Assets/*/*/asset.json` and `Environments/*/Assets/*/asset.json` (default layout), and environments with `Environments/*/environment.json`. Files are written atomically (temp file + rename).
```json
{
  "schema": 1,
  "type": "asset",
  "name": "Crate_Wood_A",
  "category": "Prop",
  "kind": "library",                 // or "unique"
  "environment": "",                 // env name when kind = "unique"
  "mesh_type": "static",             // or "skeletal"
  "engine_name": "SM_Crate_Wood_A",
  "texture_size": 2048,
  "texel_density_target": 512,       // px/m, a target only
  "created": "2026-12-07T21:23:38+00:00",
  "created_by": "austin",
  "updated": "2026-12-07T21:23:39+00:00",
  "tasks": {
    "MDL": {"status": "wip", "file": "MDL/Crate_Wood_A_MDL_v002.blend", "updated": "..."},
    "TEX": {"status": "wip", "file": "", "updated": "..."}
  },
  "exports": {
    "mesh":  {"file": "Export/SM_Crate_Wood_A.fbx", "time": "..."},
    "anims": {"files": ["Export/Anim/AS_Hero_Walk.fbx"], "time": "..."}
  }
}
```
Status values: `not_started`, `ready`, `wip`, `review`, `retake`, `approved`, `on_hold`, `omitted`. Each task can also have an `assignee` (a GM's Screen user id). Tasks per category: MDL+TEX for most categories, plus RIG+ANIM for skeletal assets, TEX only for Decal and Material, none for Lighting. `TEX/.pipeline/last_export.json` holds the time of the last Painter export.

`environment.json`:
```json
{
  "schema": 1,
  "type": "environment",
  "name": "Forest",
  "created": "...", "created_by": "austin", "updated": "...",
  "description": "",
  "ue_level": "",                    // empty = /Game/<Project>/Maps/<Env>; set by GM's Screen when another level is chosen
  "tasks": {
    "BLOCKOUT": {"status": "wip", "file": "Blockout/Forest_Blockout.blend", "updated": "...", "assignee": ""},
    "LAYOUT":   {"status": "not_started", "file": "", "updated": "..."},
    "DRESSING": {"status": "not_started", "file": "", "updated": "..."},
    "LIGHTING": {"status": "not_started", "file": "", "updated": "..."},
    "POLISH":   {"status": "not_started", "file": "", "updated": "..."}
  }
}
```
Files before v1.2.0 have `"layout": {"status", "file", "updated"}` instead of `tasks`. Readers treat it as the LAYOUT task (the newer of the two wins if both exist), and the next write moves it into `tasks` and removes `layout`.

## Test status
Tested headless in the Blender 5.3.0 Python module (Linux):
- folders and asset.json, scene setup, ACES 1.3 view transform, proxy scale ref
- ref loading (ortho and grid, no duplicates on reload)
- Collection Exporter export (UCX included in the FBX)
- Send to Painter's FBX exports and job file
- material build (links and color spaces), live texture reload
- Version Up
- New RIG and New ANIM (editable override, keyframes work), per-action animation export
- New Environment (Blockout v001, five tasks), the environment task rows, a new Layout file with the Blockout guide (wireframe, unselectable, relative link), Update Blockout Guide after a Blockout Version Up (the link is retargeted, no second library), Version Up of Blockout and Layout, an old Layout-only environment.json, Link Asset
- the Painter plugin's logic, against a mock of the Painter API

- v1.3.0 round trip: command port + token, Edit in Blender jobs (open, RIG/ANIM creation, anim import), adopting a UE asset, push parameters, level sync both ways against a stand-in `unreal` module (spawn/modify/delete, lights, cameras, proxies, second sync = in sync), asset library build and rebuild, background jobs

**Not tested** (needs a real run on Windows):
- Everything inside a real Unreal Editor (menus, remote execution, FBX export/import, actor and light properties, level save). Tested only against a stand-in.
- All dialogs and the panel UI. The popups can't open headless.
- The background ref copy's progress bar (the copy itself was tested).
- Mannequin FBX import.
- **Inside Painter 12.2**: remote scripting call/port, `project.create`/`reload_mesh`, the bake parameter names (`HipolyMesh`, `FilterMethod` = "By Mesh Name"), `bake_selected_textures_async` baking every set, the export preset JSON, and the File menu action. Already confirmed in Painter 12.2 (from Austin's log): the plugin loads, the save event fires and the job file is found. The deferred export-on-save (v1.1.1) is tested only against a mock that reproduces the lock error.
- Launching Painter from Blender, and PySide6 vs PySide2 in Painter 12.2.

If a Painter step fails, its log shows the error with the `[Pipeline]` prefix (Window > Log).
