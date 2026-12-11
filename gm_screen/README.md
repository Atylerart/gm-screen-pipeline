# GM's Screen v1.6

Standalone tracker for game and VFX projects. Each project has a type, chosen when you create it:
- **Game:** art assets and their tasks, environments, and code work (Dev Tracker). Same folders and `asset.json` files as the Blender add-on **Game Art Setup**.
- **VFX:** shots, their effects and tasks (Tracking, Assets, Anim, FX, Lighting in Blender; Comp in Nuke), and a shared asset library. Same folders and `shot.json` / `effect.json` files as the Blender add-on **Shot Setup**. See [VFX projects](#vfx-projects).

GM's Screen owns `pipeline_core.py`, the shared pipeline rules. Both add-ons ship a copy of that file.

## Install (Windows)
Run `GMScreen-Setup-1.6.0.exe`. It needs no administrator rights and nothing else installed: it brings its own Python 3.13 and Qt.
- **Windows SmartScreen** may say "Windows protected your PC" because the installer is not code-signed. Click **More info > Run anyway**.
- **Where it goes:** `%LOCALAPPDATA%\Programs\GMScreen` (your user only), with a Start Menu shortcut, an optional desktop shortcut, and an entry in Settings > Apps for uninstalling.
- **Blender add-ons (optional, ticked):** copies Game Art Setup and Shot Setup into the user add-ons folder of every Blender 5.3+ on the PC and enables them in Blender's preferences. Close Blender first; if it is open, the files are still updated and you restart Blender. Blender versions you have never started are skipped for enabling, so Blender's first-run screen can still import your old settings; enable the add-ons there once. An old single-file Shot Setup 1.0 (`scripts\addons\shot_setup.py`) is renamed to `shot_setup.py.bak`, so Blender loads the new one; if 1.0 was enabled, the new one stays enabled.
- **Painter plugin (optional, ticked):** copies `pipeline_bridge.py` to `Documents\Adobe\Adobe Substance 3D Painter\python\startup` (follows OneDrive/redirected Documents). Restart Painter if it is open.
- The last installer page lists what it did for Blender and Painter.
- **Updates:** run a newer installer over the old one. It updates in place (close GM's Screen first; it tells you if it is still running). Settings and projects are kept.
- **Uninstall:** Settings > Apps > GM's Screen. It removes the app, the shortcuts, and the add-on and plugin copies it installed. `%APPDATA%\GMScreen` (your settings) and your projects stay.
- **Later:** GM's Screen > Settings > Integrations shows the installed add-on/plugin versions and can install or update them again, e.g. after you install a new Blender.
- **Logs:** `%LOCALAPPDATA%\GMScreen\logs\gmscreen.log` (the previous run is `gmscreen.prev.log`). If something fails, GM's Screen shows the error and writes the details there. If the window stops responding for 10 s, the log gets a stack of every thread (what the app was doing at that moment), and a line with how long it hung once it recovers. A crash inside Python or Qt also writes its stack there.

**First start:** choose File > New Project (pick the folder and the type, Game or VFX), or File > Open Project and pick a project root. A folder that GM's Screen has not opened before asks for its type; it suggests VFX when it finds shot folders. The type is stored in `.gmscreen/project.json`; a project without one is a Game project. The app makes you a user from your Windows login. To rename it or add others, go to Settings > Users.
- **Settings > Applications:** check the paths to Blender, Painter, Designer, UnrealEditor and Nuke (VFX comps). Paths are filled automatically when found in the default install folders.
- **Settings > Project:** set your `.uproject` path. It is stored on this PC only.

**From source (development):** double-click `run_gm_screen.bat`. The first run creates `.venv` and installs PySide6, zstandard and av (PyAV, for ref movies). It needs Python 3.13 from python.org.

## Build the installer
`python installer/build_installer.py --addon <path to game_art_setup> --shot-addon <path to shot_setup>` builds `installer/dist/GMScreen-Setup-<version>.exe` on Windows or Linux. It needs Python 3.13 and NSIS 3 (`winget install NSIS.NSIS` on Windows), and internet the first time. It downloads pinned, SHA-256-checked packages: Python 3.13.17 from nuget.org, and PySide6-Essentials 6.12.1, shiboken6, zstandard and av 19.0.2 (PyAV with its FFmpeg DLLs) from pypi.org. It keeps only QtCore/QtGui/QtWidgets and the plugins they need, checks every DLL import is satisfied, precompiles the Python files, and refuses to build if either add-on's `pipeline_core.py` differs from the app's. The version comes from `APP_VERSION` in `gmscreen/core/constants.py`.

Pieces: `installer/gmscreen.nsi` (NSIS script), `installer/launcher/` (`GMScreen.exe`: a small C program that runs `app\gm_screen.py` with the bundled `python313.dll`, so Task Manager and the taskbar show GM's Screen; rebuilt when MinGW-w64 is installed, otherwise the prebuilt one is used), `installer/tools/make_icon.py` (icon and installer side image), `installer/licenses/` (LGPL/GPL texts for Qt, FFmpeg, x264/x265 and libiconv, and the third-party notices, installed to `licenses\`).

Installed layout: `GMScreen.exe`, `python.exe` + `python313.dll` + `python313._pth` (isolated: ignores any other Python on the PC), `Lib\` (standard library, PySide6, shiboken6, zstandard, av + `av.libs`), `DLLs\`, `app\` (this source, precompiled), `app\integrations\blender\game_art_setup\` and `shot_setup\` (the add-ons the installer and Settings > Integrations copy into Blender; background Blender jobs also load them from here), `licenses\`, `Uninstall.exe`.

The FFmpeg build inside PyAV links the GPL x264 and x265 encoders, so that part of the install is under the GPL (see `licenses\THIRD-PARTY-NOTICES.txt`). GM's Screen only reads movies with it. This matters only if you pass GM's Screen on to other people: they must be able to get the source of those components (the notice file links it).

## Install (macOS)

`installers/GMScreen-<version>-mac-arm64.zip`: Apple Silicon Macs, macOS 14 Sonoma or newer (PySide6 6.12 needs 14+).

1. Unzip it and drag **GMScreen.app** into Applications (replace the old one when you update).
2. The app is not signed or notarized (that needs a Mac and an Apple Developer ID), so macOS blocks the first start.
   Either run `xattr -dr com.apple.quarantine /Applications/GMScreen.app` in Terminal (always works), or open it once,
   then System Settings > Privacy & Security > **Open Anyway**. If macOS says the app "is damaged", use the Terminal line.
3. On the first start of each new version GM's Screen offers to install / update the Blender add-ons, the Painter plugin
   and the Unreal bridge (the Windows Setup does this step on Windows). Settings > Integrations does the same any time.

Mac locations: settings `~/Library/Application Support/GMScreen`, logs `~/Library/Logs/GMScreen/gmscreen.log`, Blender
add-ons `~/Library/Application Support/Blender/<ver>/scripts/addons`, Painter `~/Documents/Adobe/Adobe Substance 3D
Painter/python/startup`, Unreal bridge `~/Documents/UnrealEngine/Python`. Apps are found in `/Applications`
(Blender*.app, Adobe Substance 3D Painter, Nuke*/Nuke*.app) and `/Users/Shared/Epic Games/UE_5.*` (Unreal); Settings
stores Mac apps as `.app` bundles and GM's Screen runs the program inside them.

## Build the Mac app

    pip install ziglang zstandard            # zig builds the launcher; zstandard unpacks conda packages
    python installer/mac/build_mac.py --addon <game_art_setup> --shot-addon <shot_setup>

Runs on Linux or macOS (build on a local disk). Output: `installer/mac/dist/GMScreen-<version>-mac-arm64.zip`.
Runtime: Python 3.13 from conda-forge (osx-arm64; python.org builds are not reachable from the build machine) +
PySide6/shiboken6 universal2 wheels thinned to arm64, pruned like the Windows build; every download is SHA-256 pinned.
`installer/mac/launcher.c` is `Contents/MacOS/GMScreen`: it loads the bundled libpython and runs `gm_screen.py` in
process (Dock / menu bar show GM's Screen), ignores PYTHON* variables, and sets nothing that Blender/Painter/Unreal
inherit. `macho.py` thins fat files and checks that every library link resolves inside the bundle or to macOS.

## Pages (Game projects)
| Page | What it does |
|---|---|
| Dashboard | Counts (assets, approved tasks, waiting for review, retakes, open issues), progress per category, my open work, review queue, recent activity, "Since you were last here". One click jumps to the item. |
| Assets | Grid view (thumbnail, rolled-up status, a pill per task) or List view (sortable columns, a status pill per task). Search covers name, tags and description. Filters: category, library/environment, status, task, task status and assignee. Right-click a selection to set status, assign or delete in bulk (also the Delete key). Clicking selects only: tasks open from the task rows in the detail panel. Clicking empty space clears the selection and the detail panel. Tree rows start collapsed. |
| Environments | Same browser, for environments and their five tasks (see [Environments](#environments)). |
| Detail panel | **Tasks:** a sub-tracker per task, with status, assignee, work file and an Open button (Create when the file does not exist yet; the `⋯` menu also opens in Painter/Designer or the folder, and Check in to Plastic). **Versions:** the task's Plastic check-in history (who, when, comment); Roll back makes the selected check-in the newest one again, as a new check-in. **Notes:** a thread per asset, optionally tagged with a task. **Info:** description, tags, exports. **Activity:** the item's history. Right-click the thumbnail to set a custom one. |
| Dev Tracker | Issues (Bug, Feature, Task, Chore). Status: Backlog, Todo, In Progress, In Review, Done, Canceled. Each issue has a priority, assignee, milestone, labels, linked assets, a Markdown description and comments. Views are List and Board; drag cards between Board columns. |
| Activity | Project-wide log in plain sentences ("Sam set Crate MDL to Review"), relative times (exact time on hover), new entries in bold, search plus person and kind filters. Click an entry to go to its item. |

Every button, field and filter has a tooltip; Help > Status key explains each status code. The window remembers its size, page, splitters, filters and list/grid view per project.

Shortcuts: Ctrl+N new asset, Ctrl+Shift+N new environment, Ctrl+I new issue, Ctrl+M my tasks, F5 refresh.

## Environments
An environment has five tasks, in pipeline order. Blockout and Layout are Blender work files; the other three are done in Unreal, in the environment's level.

| Task | Code | Where | Open does |
|---|---|---|---|
| Blockout | BLK | Blender: `Blockout/<Env>_Blockout.blend` | Opens the work file. With none yet, builds it in background Blender: metric units, the preview look, a `Ref` collection with the scale reference (mannequin or 1.8 m proxy), and an empty `Blockout` collection for the greybox. |
| Layout | LAY | Blender: `Layout/<Env>_Layout.blend` | Opens the work file. With none yet, builds it with `Library_Instances` and `Unique_Instances` (for Link Asset), and the Blockout file's `Blockout` collection linked into `Blockout_Guide` as a wireframe guide (not selectable, not rendered). |
| Set Dressing | DRS | Unreal | Opens the environment's level in Unreal. |
| Lighting | LGT | Unreal | Same level. |
| Polish | POL | Unreal | Same level. |

**The level:** `/Game/<Project>/Maps/<Env>` (the UE style guide keeps every map in `/Game/<Project>/Maps`, with no prefix). The `⋯` menu of a UE task can point the environment at another level (pick its `.umap`) and back to the default; the choice is stored in `environment.json` (`ue_level`).
- **Opening:** if Unreal already has your project open, the level opens there (Unreal first asks to save unsaved changes; Cancel keeps the current level). Otherwise GM's Screen starts Unreal Editor with the level. If Unreal is open but GM's Screen cannot reach it, it asks before starting a second editor.
- **A level that does not exist yet** is created first from the template you pick, the same ones as Unreal's File > New Level: Basic (sun, sky, fog and a floor), Open World (World Partition with a landscape), Empty Level, Empty Open World. With Unreal open, it is created there; otherwise Unreal's command-line tool creates it (`UnrealEditor-Cmd -run=pythonscript`, no window, this can take a minute), then the editor starts with it.
- **Needs:** the UnrealEditor path (Settings > Applications) and the project's `.uproject` (Settings > Project). Opening an existing level needs nothing in the UE project. Creating a level, and opening it in an editor that is already open, need the **Python Editor Script Plugin**, and the open editor needs **Enable Remote Execution** (Project Settings > Plugins > Python), as for Push to UE5.
- Opening a task that is Not Started or Ready sets it to In Progress, as for files.

**In Blender (Game Art Setup 1.5):** New Environment saves the open scene as the Blockout file. In a Blockout or Layout file, the Pipeline panel shows the task's status, assignee and latest note, a Check In button, the other tasks (Open, or Create when there is no file yet), Update Blockout Guide (in a Layout file) and Link Asset. The Unreal box is a collapsed sub-panel. The panel only shows in Game projects (Shot Setup only in VFX projects).

**Environments from 1.2 and older** had only a Layout task (`"layout"` in `environment.json`). They show all five tasks, with Layout as it was; the file gets the new `tasks` block at the next change. If an older add-on still writes `"layout"` after that, the more recent of the two counts.

## Folder layout (Game projects)
Default since 1.6.0 (every name below can be changed per project, see below):
```
<Project>/
  Assets/<Category>/<Asset>/          asset.json, Ref/, MDL/, TEX/, RIG/, ANIM/, Publish/<TASK>/
  Environments/<Env>/                 environment.json, Ref/, Blockout/, Layout/, Assets/<Asset>/..., Publish/
  Ref/  Documents/  Story/            project-wide reference, documents and story
  .pipeline/BlenderAssetLibrary.blend the Blender asset library (mirrors Unreal's Content Browser)
  .gmscreen/                          tracker data (project.json, users, notes, issues, activity, layout.json)
  **/.local/                          per-person exports (Live in Unreal, Painter textures); not checked in
```
Work files have one name per task, no version number: `MDL/<Asset>_MDL.blend`, `TEX/<Asset>.spp`,
`Blockout/<Env>_Blockout.blend`. Plastic keeps the history (detail panel > Versions). VFX projects keep `_v###`.

**Project folders:** `Ref/`, `Documents/` and `Story/` at the project root, for project-wide material. GM's Screen
creates them (new projects, and on opening older ones); Tools > Open folder opens them. They are renamable too.

**Changing names:** Settings > Folder Layout (Game projects) has a field per folder and file name, a preview, and
checks (no empty, duplicate or invalid names; the work file, Publish and Unreal link roles cannot be removed, only
renamed). Review and apply lists every move, does them as Plastic moves, fixes the links inside `.blend` files,
saves `.gmscreen/layout.json` and checks it all in as one change (`[GMS layout]`). It refuses while you have
checked-out or changed files. Everyone else gets the new layout with their next update; GM's Screen, both add-ons,
the Painter plugin and the Unreal bridge read `layout.json`. Older names stay known, so Unreal assets tagged with an
old path still resolve.

**Projects from 1.5 and older** (`Library/`, `00_Ref`, `Unique`, `_v###` files, `AssetLibrary/`): GM's Screen shows
**Upgrade project** only for these. It lists every move (the newest `_v###` becomes the work file, older ones go to
`_OldVersions/` in the same folder), then moves through Plastic and fixes `.blend` links.

**Deleting:** right-click > Delete (or the Delete key) removes assets or environments through Plastic (`cm rm`, undoable
until checked in), cleans the references to them, and moves files Plastic does not control to `.local/Deleted`.

## Team features (Plastic)
- **Check in:** each task row (and Blender's Pipeline panel) has Check in; it checks in the task's files and keeps
  your lock so you can keep working.
- **Tracker data** (`.gmscreen/`, `asset.json` and the like) is checked in automatically every 2 minutes with the
  comment `[GMS tracker]`, so statuses and notes reach the team without anyone thinking about it.
- **Incoming:** the toolbar shows "N new from the team" when the workspace is behind; click to update.
- **Publish notices:** when a publish finishes, fails or waits on someone, a notice says so.
- **Setup check** (Help > Setup check, and on project open): your name, app paths, add-ons and plugin, Unreal
  project, version control, publish trigger, lock rules. Each problem has a Fix button; the window stays open and
  updates as you fix things.
- **Connect to version control** (Setup check > Version control > Connect…): pick the system from a list (Plastic
  now; `core/vcs.py` takes more providers), then the organization/server (every one your client knows; sign-in is checked per
  organization, Sign in… opens Plastic), the workspace (a new one in the project folder with a name you choose, or
  an existing one: the project moves into it, or the project already there opens) and the repository (or New
  repository…). A new workspace makes the project folder a Plastic workspace, adds the ignore rules (`.local`, staging folders) and can do the first
  check-in. "None" keeps the project on this PC. The choice is stored in `.gmscreen/project.json` (`vcs`).
- **Show in GM's Screen:** from Unreal (asset or actor right-click menu) and Blender (Pipeline panel). Brings
  GM's Screen forward on that item, starting it if needed.

## Statuses
Task statuses follow ShotGrid's set, plus Kitsu's Retake: Not Started, Ready, In Progress, Review, Retake, Approved, On Hold, Omitted.

The asset status is worked out from its tasks, ignoring Omitted ones. All approved gives Approved. Otherwise the first match wins: any Retake gives Retake, any Review gives Review, and any In Progress (or a mix including Approved) gives In Progress. All On Hold gives On Hold, any Ready gives Ready, and anything else stays Not Started.

The ids `not_started`, `wip`, `review` and `approved` are the same as add-on v1.0, so existing `asset.json` files work as they are.

## Automation
- **New Asset / New Environment** (app):
  1. Shows a review of everything it will write.
  2. Creates the folders and `asset.json` / `environment.json`.
  3. Copies the reference images.
  4. Runs Blender in the background with the Game Art Setup add-on to build and save `MDL/<Asset>_MDL.blend` (or `Blockout/<Env>_Blockout.blend`) with its collections, scale reference and refs.
  5. Assigns the tasks to you.
- **Open:** opens the task's work file in the right app (in the Blender that is already running when the Game Art Setup add-on is loaded there, else a new Blender): `.blend` in Blender, `.spp` in Painter, `.sbs` in Designer. With no `.spp` yet, it offers the MDL file, because Send to Painter in Blender creates the Painter project. Opening a task that is Not Started or Ready sets it to In Progress; you can turn this off in Settings.
- **Live refresh:** the project is read on background threads, so the window keeps responding. Every 3 s the app lists the project's folders and re-reads what changed. Changes from Blender, Painter or a Plastic update show up on their own. See [Large, cloud and network folders](#large-cloud-and-network-folders).
- **Thumbnails:** taken from the preview Blender stores inside the latest `.blend`. Without one, it falls back to the first `T_*_BC` texture, then the first ref image. A custom `thumbnail.png` in the asset folder wins over all of these.
- **Push to UE5:** imports into the open Unreal Editor through Python remote execution. It needs two settings in the UE project: the **Python Editor Script Plugin** enabled, and **Project Settings > Plugins > Python > Enable Remote Execution** on.
  - Destination: `/Game/<Project>/<Category>/<Asset>`, or `/Game/<Project>/Environments/<Env>/<Asset>` for unique assets. Assets are grouped by asset, per the UE style guide.
  - **Mesh:** FBX import. Static meshes are combined and keep UCX collision. Skeletal meshes reuse `SKEL_<Asset>` if it exists, else create it and rename the new skeleton and physics asset to `SKEL_` / `PHYS_`.
  - **Textures:** `T_*` files. N uses Normalmap compression and ORM uses Masks, both with sRGB off.
  - **Materials:** a project master material `M_Master_Standard` (BaseColor, Normal, ORM to AO/Roughness/Metallic, Emissive with strength), created once. It also creates `MI_<TextureSet>` per set and assigns it to the mesh slot of the same name.
  - **Animations:** `AS_*` files go into `Animations/` on the asset's skeleton.

## Round trip: Unreal, Blender and Substance Painter
Edit any asset or level in the app that suits the change, then send it back. References stay intact both ways: pushes reimport into the same Unreal assets, so every level and Blueprint that uses them updates.

**One-time setup**
1. Run the installer with **Unreal Editor menus** ticked (or Settings > Integrations > Install / update). It installs the GM's Screen bridge for your Windows user, for every Unreal project: `Documents\UnrealEngine\Python\gms_bridge` and an `init_unreal.py` that loads it. If you already have your own `init_unreal.py` there, it is kept and two marked lines are added.
2. In GM's Screen, open the project, go to **Settings > Project**, choose the `.uproject` and click **Set up Unreal project**. It enables the Python Editor Script Plugin, Editor Scripting Utilities and Python remote execution, and writes `GMScreen.json` next to the `.uproject`, which tells Unreal where the pipeline project is. Check the `.uproject`, `Config/DefaultEngine.ini` and `GMScreen.json` in to Plastic so the whole team gets them. Each teammate still installs the bridge with the installer, because it is per user.
3. Restart Unreal Editor. The Output Log shows `[GM's Screen] Bridge 1.0.0 loaded`.

**In Unreal**
| Where | Entry | What happens |
|---|---|---|
| Content Browser, right-click a Static Mesh or Skeletal Mesh | **Edit in Blender** | Opens the asset's latest MDL file in your running Blender, or starts Blender with it. |
| Content Browser, Skeletal Mesh | **Edit Rig in Blender** | Opens the RIG file, creating it from the MDL file if there is none. |
| Content Browser, Animation Sequence | **Edit in Blender** | Opens the ANIM file with that action active. An animation Unreal has but Blender does not is imported into the ANIM file. |
| Content Browser, Material Instance, Material, Texture or mesh | **Edit in Substance** | Opens the asset's `.spp` in Painter. Material assets open their `.sbs` in Designer. With no `.spp` yet, Blender exports low/high in the background and Painter creates and bakes the project. |
| Viewport or Outliner, right-click actors | **Edit in Blender** | One mesh actor: edits its asset. Several actors, or other actors: Edit Level in Blender with those actors selected. Blueprints are not edited in Blender: use Edit in Blender on the mesh they use. |
| Viewport or Outliner, and main menu **GM's Screen** | **Edit Level in Blender** | Saves the level, opens the environment's Blender file (Layout, else Blockout, else a new Blockout) and syncs it, with the review list in Blender. A level that is not an environment yet becomes one. |
| Main menu **GM's Screen** | **Sync Blender Asset Library** | Mirrors the Content Browser into the project's Blender asset library (below). |

**Assets that are not in the pipeline yet** (Fab, Megascans, older imports): Edit in Blender or Edit in Substance offers to copy them into the library. Unreal exports the mesh, its textures (as reference, in `00_Ref/ue_source`) and, for an animation, the animation. Blender asks for the name, category and environment, then creates the asset folder, `asset.json` and `MDL/<Asset>_MDL_v001.blend` (skeletal: also `RIG` v001; animations: an `ANIM` file). `asset.json` remembers the original Unreal path (`"ue": {"mesh": ...}`), so pushes go back to that same asset.

**Back to Unreal**
- **Blender, Pipeline > Unreal Round Trip > Push to UE5:** saves, exports, and reimports in place. MDL and RIG files push the mesh and textures; an ANIM file pushes its animations. **Push on Save** does this on every Ctrl+S. If the Unreal asset was changed in Unreal after the last push (for example with Modeling Tools), Blender's version still wins and you get a note.
- **Painter, Ctrl+S:** exports the textures as before, then reimports them into the open Unreal Editor (same texture assets). Existing material instances only get their texture slots set: parents, tints and tiling set in Unreal stay. Switch this off in Settings > Project > Round trip.
- **Blender, environment file > Sync Level with UE5:** see below.

**Levels: Blender layout file <-> Unreal level**
Block out, lay out and dress in either app; a sync carries every change across.
- Every placed object has a permanent id: a `gms_id` custom property in Blender and a `gms:<id>` actor tag in Unreal. Duplicates get new ids on the next sync.
- Mapping: a library asset instance (linked collection) is a Static Mesh Actor using `SM_<Asset>`. A mesh made in the layout file becomes its own static mesh, `/Game/<Project>/Environments/<Env>/Layout/SM_<Env>_<Mesh>`, reimported when its geometry changes. Point, spot, area and sun lights, cameras (Cine Camera), and empties (Target Points) map both ways. Collections are Outliner folders, parenting is attachment.
- Unreal actors Blender cannot edit (Blueprints, sky, fog, volumes, Player Start...) come in as proxies: an empty you can move, with the Blueprint's static meshes drawn locked. Moving the proxy moves the actor; what is inside stays in Unreal. Duplicating a proxy in Blender places another one in Unreal. Meshes that are not pipeline assets come in with their real geometry (exported by Unreal); edit them in Blender by first using Edit in Blender on them, which brings them into the library.
- Units: Blender metres, Z up, right-handed; Unreal centimetres, Z up, left-handed. Positions convert as (x, -y, z) x 100 and rotations are mirrored to match. Light power converts between Blender watts and Unreal candelas (lux for the sun) at 683 lm/W. Unreal light colours are 8-bit, so Blender colours are rounded to the same steps.
- **Which side wins:** each sync stores the last synced state (`<Env>/.pipeline/level_sync.json`). A change made on one side since then goes to the other side. When both sides changed the same thing differently, the review list shows a conflict: by default the side you synced from wins (Blender for Sync Level with UE5, Unreal for Edit Level in Blender), and you can pick per row. Meshes made in the layout file are edited in Blender, and a geometry change in Unreal is reported, not pulled.
- **Review list:** every add, move, setting, folder and delete is a row you can untick. An unticked row stays pending and comes back next time. Deletes are unticked by default (Settings > Project > Round trip changes that).
- The sync saves the Blender file and the Unreal level (and the packages it imported).
- Only loaded actors take part: in a World Partition level, load the regions you want to sync first. Foliage instances and Landscape are not synced.

**Blender asset library = Unreal Content Browser**
**Sync Blender Asset Library** (Unreal's GM's Screen menu, or Blender's Pipeline > Unreal Round Trip) lists every Static Mesh, Skeletal Mesh and Blueprint under `/Game` (plus `/Engine/BasicShapes`; all of `/Engine` if you tick it in Settings) and builds `<project>/AssetLibrary/<Project>_Library.blend` in a background Blender:
- Catalogs match the Content Browser folders (`Game/MyGame/Prop/Crate`...).
- Pipeline assets link the export collection of their published MDL/RIG file (`<asset>/Publish/MDL`), so they show what was last checked in (see [Publishing](#publishing-game-projects)). Other meshes use the geometry Unreal exported (cached in `AssetLibrary/.cache`, only re-exported when the Unreal asset changes). Blueprints show their static meshes.
- Previews: the asset's `thumbnail.png` if there is one, else a small Cycles render (CPU, cached).
- Blender registers the library itself (Preferences > File Paths > Asset Libraries, import method Link) when you open a file of the project. Drag assets from the Asset Browser into a layout: Sync Level places the same Unreal assets in the level.

**How the apps talk:** to Unreal, through Unreal's Python remote execution (as Push to UE5 always did). To Blender, through a local port (127.0.0.1:60055) that the Game Art Setup add-on opens; only commands with your user's key (`%APPDATA%\GMScreen\roundtrip_token`) are accepted. If Blender is not running, it is started with the file. If two Blenders are open, the first one gets the commands. To Painter, through its remote scripting, else Painter is started with the job, as Send to Painter does.

## Publishing (Game projects)
A **publish** is the shared copy of a task's output: `<asset>/Publish/<TASK>/` (and `<env>/Publish/<TASK>/`). Unreal, the
Blender asset library and every layout read the publish, never someone's work file. Nobody presses Publish: **a Plastic
check-in publishes**. Saves stay yours until you check in. VFX projects are not published.

| Action | You see it | The team sees it |
|---|---|---|
| Save in Blender or Painter | yes, in your Unreal and your layouts (live) | no |
| Check in to Plastic (any client) | yes | yes: the publish, the shared Unreal asset, every layout |
| Undo / abandon your changes in Plastic | your Unreal goes back to the publish | no change |

**What is published**
| Task | Files in `Publish/<TASK>/` (fixed names) |
|---|---|
| MDL | `<Asset>_MDL.blend` (a copy of the work file) and `SM_<Asset>.fbx` (or `SK_`) |
| RIG | `<Asset>_RIG.blend` and `SK_<Asset>.fbx` |
| ANIM | `<Asset>_ANIM.blend` and `Anim/AS_*.fbx` |
| TEX | `T_<Set>_<Map>` textures from `TEX/Export` (Painter exports them on save) |
| BLOCKOUT, LAYOUT | `<Env>_<Task>.blend` |

Each folder has `publish.json`: who, when, from which work file version and changeset, the check-in comment, every file
with its size and SHA-1, and the validation result. There is **one live version**: a new publish replaces the folder.
Older versions are in Plastic's history (`Publish/` is checked in).

**What happens on a check-in** (in the background, on the computer that checked in)
1. Plastic's check-in trigger (Settings > Project > Install check-in trigger) runs `GMScreen.exe --publish-trigger`,
   which queues the changeset and returns at once. Without the trigger, GM's Screen finds your new check-ins within a
   minute while it is open, and at its next start.
2. Background Blender exports the checked-in work file into a staging folder: meshes and animations with the same
   settings as Export Mesh / Export Animations, and a copy of the `.blend` with its links kept. The work file and the
   asset's `Export` folder are not touched.
3. **Validation.** Errors (no `EXPORT_` collection, no mesh, an empty mesh, a skeletal asset without an armature, no
   actions in an ANIM file, no textures, a texture that is not a power of two) stop the publish: the previous publish
   stays live and the task shows "Publish failed: ..." in red. Warnings (collision names, unapplied scale, no UV map, no
   material, missing BC/N/ORM maps, maps of different sizes, textures larger than the asset's size, links to work files)
   publish anyway and show in amber. The artist is never interrupted.
4. The publish replaces `Publish/<TASK>/`.
5. **Unreal** (MDL, RIG, ANIM, TEX): the shared Unreal assets are reimported from the publish, at the same paths, so
   every level and Blueprint keeps its references. Their `.uasset` files are checked out first. If someone else has one
   checked out, Unreal is not updated and the task shows "Waiting on <name>"; nothing retries by itself. Use the task's
   `⋯` > Update Unreal from the publish once they check in, or the next check-in of the asset does it. If your Unreal
   Editor has the project open, the import runs there; otherwise Unreal's command-line tool does it without opening a
   window (`UnrealEditor-Cmd -run=pythonscript`, a minute or more).
6. The publish, the asset's json and the Unreal assets are checked in as one changeset, commented
   `[GMS publish] <Asset> <TASK> #<n> from cs:<n>`. Those check-ins never publish again.

The log is `%LOCALAPPDATA%\GMScreen\logs\publish.log` (`~/Library/Logs/GMScreen/publish.log` on a Mac).

**Locks.** Opening a work file (GM's Screen Open, Blender, Painter, Unreal's Edit in ...) checks it out in Plastic, which
takes the exclusive lock when the repository has lock rules. Anyone else gets "locked by <name>": GM's Screen offers a
read-only open, Blender's Pipeline panel and Painter say "Read only", and nothing is pushed to Unreal from that copy. Set
the lock rules once (Unity Cloud org admin): Unity Dashboard > Development > Version Control > Settings > Lock Rules >
Repository lock rules > Configure, Branches `*`, File extensions `*.blend, *.spp, *.sbs, *.uasset, *.umap`
(Settings > Project > Lock rules... shows this). Saving a file you hold puts an Approved or Review task back to In
Progress; the last publish stays live until you check in.

**Live in your own Unreal.** While you work, each save in Blender (MDL, RIG, ANIM) and Painter reimports into your open
Unreal Editor ("Live in Unreal" in the Blender panel, on by default; Painter: Settings > Project > Round trip). Those
`.uasset` changes are local to your workspace until you check in. In your own layouts, assets you have pending changes on
are shown from your work file instead of the publish; the layout is still saved pointing at the publish. If you undo
your changes in Plastic, GM's Screen puts your Unreal back to the publish within a minute.

**In GM's Screen:** each task row shows its publish ("Published #3 · austin · date", a warning, "Publish failed", or
"Waiting on <name>"). The More menu has Check in to Plastic (that publishes), Open published files and Update Unreal from the
publish. There is no publish button: a failed publish shows a notice with **Try again** (only when the task has
nothing pending, so nothing unshared is published). Settings > Project > Publishing
shows whether publishing is on (the project must be in a Plastic workspace, with `cm` installed) and installs the trigger.

## VFX projects
Pages: **Dashboard, Shots, Assets, Activity** (no Environments or Dev Tracker). The root is any folder you choose. Shots and effects already on disk are picked up as they are.

| Page | What it does |
|---|---|
| Dashboard | Shots, effects, assets, approved tasks, waiting for review, effects delivered, overdue shots. Progress by sequence, my open work, review queue, due soon and overdue shots, recent activity. |
| Shots | Tree of shots and their effects with a thumbnail, status, a pill per task (TRK, AST, ANM, FX, LGT, CMP), frames, due date, assignees and last update. A shot row rolls up each task over its effects. Search, and filters for sequence, status, task and task status, assignee and due date (overdue, within 7 days, has a date, none). Right-click a selection to set status or assign (all tasks or one task), mark delivered, add an effect, or open folders. |
| Shot detail | **Effects**, **Source** (track folders, ref movies), **Notes**, **Info** (description, due date, frame range and fps override, sequence, tags), **Activity**. Buttons: New Effect, Open Folder, Open Source, Play Ref. |
| Effect detail | **Tasks:** a sub-tracker per task with its own thumbnail, status, assignee, latest version and Open. **Versions**, **Assets** (the breakdown: which library assets the effect uses; Add / Remove), **Notes**, **Info**, **Activity**. Buttons: Open Folder, Open Delivery, Mark Delivered. |
| Assets | The shared asset library, by type: Character, Creature, Vehicle, Prop, Environment, FX. Tasks per type: Model, Texture, Rig, LookDev (FX assets: FX, LookDev). Grid or List, with a "Used in" count; the detail panel lists the effects that use the asset. |
| Activity | Project-wide log. |

Shortcuts: Ctrl+N new shot / effect, Ctrl+Shift+N new asset, Ctrl+M my tasks, F5 refresh.

**Statuses:** the 8 above plus **Delivered** after Approved. An effect's status rolls up its tasks and a shot's status rolls up its effects. Delivered needs every part delivered; a mix of Approved and Delivered is Approved. The **sequence** is the letters of the shot code (ELOT0229 is in ELOT) unless Info sets another.

**New Shot / Effect** runs the shot pipeline of the Shot Setup add-on from the app:
1. Pick the source folder. The shot code (3-5 letters + 3-5 digits) is read from its path.
2. Effect name, the first Blender task, the source items to copy (and whether to overwrite), the track file to import (Alembic, then USD, then FBX, or Skip), description, due date, and whether to assign it to you.
3. A review lists every folder and file. Nothing is written before OK.
4. It creates the shot folder (or reuses it) with `Source` and the `[EffectName]` placeholder, the effect folder, `shot.json` and `effect.json`, then copies the source items into `<Shot>\Source` (with a progress bar and Cancel).
5. Background Blender saves `<Effect>\CG\<Task>\<SHOT>_<Effect>_<Task>_v001.blend` from your startup scene, left as it is (it is your template), with the track imported: a Tracking collection, the scene camera, the track's frame range, the ref movie's frame rate, and the ref movie as camera background. The frame range and fps go into `shot.json`.

**Open a task:** opens the latest version, `.blend` in Blender and `.nk` in Nuke. With no file yet, a Blender task gets its v001 built as in step 5. Comp gets a starting `<SHOT>_<Effect>_Comp_v001.nk` (frame range, fps and format of the shot, and a Read node for the ref movie) in `<Effect>\Comp`, opened in Nuke. Versions are the `_v###` files in the task folder and its `Output` folder. Library assets: Texture opens in Painter (save the project as `Texture\<Asset>_Texture_v001.spp`); the other tasks get `<Task>\<Asset>_<Task>_v001.blend` from your startup scene.

**Task status without effect.json:** an effect made by hand has no `effect.json`. Until someone sets a status, a task with a file counts as In Progress and one without as Not Started. Setting a status, an assignee or a file writes `effect.json`.

**Thumbnails:** a shot shows a frame from the middle of its ref movie (`<SHOT>_<plate>_ref_HD_vNN.mp4` or `.mov` in Source), or `thumbnail.png` in the shot folder. Each task has its own: `CG\<Task>\thumbnail.png` (right-click the task thumbnail to set one), else the newest image or movie in the task's `Output`, else the preview inside the latest `.blend`. An effect shows its tasks' thumbnail (Comp first), else the shot's. Frames are read with PyAV on background threads and cached in `%LOCALAPPDATA%\GMScreen\cache`.

**Shot info:** the frame range and fps come from `shot.json` when set, else from the track files (`.nk`, `.ma`, `.usda`), else from the ref movie's length (shown as "from ref movie length"). Resolution comes from the ref movie.

**Layout:**
```
<root>/                               any folder
  .gmscreen/project.json              "mode": "vfx" (plus users, notes, activity as in Game projects)
  <SHOT>/shot.json                    description, due, tags, source, sequence, frame_in/frame_out/fps
  <SHOT>/Source/                      <SHOT>_<plate>_track_vNN/, <SHOT>_<plate>_ref_HD_vNN.mp4, plates
  <SHOT>/[EffectName]/                template placeholder, kept for manual work
  <SHOT>/<Effect>/effect.json         tasks (status, assignee, file), assets (breakdown), description, tags
  <SHOT>/<Effect>/CG/<Task>/          <SHOT>_<Effect>_<Task>_v001.blend, Output/
  <SHOT>/<Effect>/Comp/               <SHOT>_<Effect>_Comp_v001.nk, Output/
  <SHOT>/<Effect>/Delivery/
  Assets/<Type>/<Asset>/asset.json    "domain": "vfx"; folders Ref, Publish, Model, Texture (+Export), Rig, LookDev, FX
```

## Large, cloud and network folders
GM's Screen reads the project on background threads, so the window stays usable on a Google Drive, a network share or a project with hundreds of shots. The status bar shows "Reading project… N of M" on the first read, and shots and assets appear as they are read.
- **What it reads:** one listing per folder (names, sizes and dates; on Windows this comes in a single call per folder) and the small json files (`shot.json`, `effect.json`, `asset.json`, `environment.json`, `.gmscreen`). A json file is read again only when its size or date changes.
- **Thumbnails** are the only file contents it opens: a frame of the ref movie, the newest image in an `Output` folder, or the preview at the start of a `.blend` (only the first blocks, not the whole file). They load on background threads, newest request first, and are cached per file version in `%LOCALAPPDATA%\GMScreen\cache`, so each one is read once. On Google Drive for desktop in streaming mode, those reads make Drive download that part of the file.
- **Live refresh:** every 3 s it lists the project's folders down to the task folders and compares them with the last read. When that check is slow (large or remote folders), it runs every 10 s, 30 s or 60 s instead. Only a change re-reads the project. A full re-read also runs every few minutes, to catch changes that a folder listing does not show. F5 re-reads now.
- **Writes** (status, assignee, notes) go to disk right away and show at once; the re-read in the background follows.

## Data and version control (Plastic SCM)
Everything is in the project folder, so Plastic shares it:
- `asset.json` and `environment.json` hold task status, assignee, file, description, tags and exports. The add-on and GM's Screen both read-modify-write them and keep each other's fields. `environment.json` has `tasks` (BLOCKOUT, LAYOUT, DRESSING, LIGHTING, POLISH) and `ue_level` (empty = `/Game/<Project>/Maps/<Env>`).
- `.gmscreen/project.json` holds the name, issue prefix and UE content root.
- `.gmscreen/users.json` holds users.
- `.gmscreen/issues/<KEY>.json` holds one file per issue.
- `.gmscreen/notes/<item>/<time>_<user>_<id>.json` holds one file per note.
- `.gmscreen/activity/<user>.jsonl` is the activity log, one file per user.

Because each note, issue and log has its own file, two people rarely edit the same file. JSON is written with stable formatting so Plastic can merge it line by line. Check in `.gmscreen/`.

Per-PC settings (app paths, your user, your `.uproject`) are in `%APPDATA%\GMScreen\settings.json`, outside the project.

Suggested `ignore.conf` lines:
```
*.tmp
**/TEX/.pipeline
```

Game projects in a Plastic workspace: opening a work file always checks it out (see [Publishing](#publishing-game-projects)). Other projects: Settings > Applications can run `cm checkout` before opening a file; this is off by default.

Add `**/Publish/.gms_*` to `ignore.conf` (staging folders of a publish in progress).

## Growing to a team
All reads and writes go through `gmscreen/core/project.py` (the `Project` class). A server backend (PostgreSQL with a small API, or Kitsu/AYON) would replace that class with the same methods. The UI would not change.

## Layout
```
gm_screen.py                  entry point
gmscreen/core/pipeline_core.py  shared rules (copied into both Blender add-ons and the Unreal bridge)
gmscreen/core/project.py       storage layer (game and VFX projects)
gmscreen/core/shots.py         VFX shots and effects: scan, task status from files, track / ref info
gmscreen/core/media.py         movie info and frames (PyAV)
gmscreen/core/blendthumb.py    reads .blend thumbnails (zstd and legacy formats)
gmscreen/core/launch.py        open in DCCs, Plastic checkout
gmscreen/core/jobs.py          background Blender jobs, ref and source copy, starting Nuke comp script
gmscreen/core/ue.py            UE5: push through remote execution, open / create environment levels
gmscreen/core/roundtrip.py     round trip links (Unreal remote execution, Blender port, Painter), UE project setup
gmscreen/core/levelsync.py     level sync model, Blender <-> Unreal transforms, three-way merge
gmscreen/ue_bridge/            the Unreal bridge (installed per user to Documents/UnrealEngine/Python)
tools/sync_shared.py           copies the shared modules into the add-ons and the bridge (the build checks them)
gmscreen/core/integrations.py  installs/updates/removes the Blender add-ons, Painter plugin and Unreal bridge (installer + Settings)
gmscreen/scripts/blender_setup.py   runs inside Blender (-b): game asset/env scenes, VFX shot and asset files
gmscreen/scripts/blender_enable_addon.py  enables the add-ons in Blender's preferences (-b)
gmscreen/scripts/ue_import.py       runs inside Unreal
gmscreen/ui/...                PySide6 UI (ui/shots.py: Shots page and shot/effect detail; ui/media.py: thumbnail worker)
gmscreen/resources/            app icon (.png window icon, .ico for the exe and installer)
installer/                     Windows installer build (see Build the installer)
```

## Test status
**1.5.0 (publishing), tested on Linux with Blender 5.3's Python module, PySide6 6.12 offscreen and a stand-in `cm` (no
Plastic server here):**
- A check-in of an MDL work file -> trigger queue -> worker -> background Blender export -> `Publish/MDL` with
  `Crate_MDL.blend`, `SM_Crate.fbx` and `publish.json` -> checked in as a `[GMS publish]` changeset; the asset's `Export`
  folder untouched. TEX publish from `TEX/Export`, a broken texture keeping the previous publish live with "Publish
  failed", our own publish check-ins not queued again, catch-up finding a check-in once.
- Locks: a second user is refused with the owner's name; the Unreal step stops with "Waiting on <name>" without running
  Unreal, and goes through after they check in.
- Live: undoing a live-pushed change sends the publish back to Unreal and undoes the `.uasset` files.
- Blender: Link Asset and the asset library link the publish; in a layout, an asset with pending changes is swapped to
  the work file in memory while the saved file keeps the publish path. GM's Screen task rows and Settings > Project.
- **Not tested:** real Plastic / Unity Version Control (`cm` output formats of `fileinfo`, `status --short`, `find`,
  `diff`, `trigger create`, lock messages), the after-clientcheckin trigger firing from the Plastic GUI on Windows and
  macOS, Unity Cloud lock rules, any real Unreal Editor (remote execution and the command-line import), Painter 12.2,
  Blender's UI (lock popup, panel lines) in a real window.

**1.4.0 (round trip), tested on Linux with Blender 5.3.1's Python module, a stand-in `unreal` module, a stand-in Painter API and PySide6 6.12 offscreen:**
- Transforms: 200 random rotations, positions and scales (meshes, and lights/cameras with their different forward axis) convert Blender -> Unreal -> Blender exactly, and point the same way.
- Level sync, Blender with the real Unreal bridge code running against the stand-in editor in the same process: first sync (layout mesh, library instance, lights, camera to Unreal; engine cube, Blueprint, point light, sky light to Blender), the library asset pushed first because it was missing in Unreal (the import ran with Interchange's FBX import switched off and back on), the layout mesh imported as `SM_<Env>_<Mesh>`, a second sync with nothing to do, a move and a light change in Unreal, a conflict resolved per row, a delete left pending then applied, duplicates getting new ids.
- Unreal menus: entries registered in the asset, actor and Outliner menus and the GM's Screen main menu; Edit in Blender on a library actor (opens the MDL file), on several actors (level sync with them selected), on a Blueprint (message), on a Fab mesh (adopt); Edit in Substance on a material instance with no `.spp` (background Blender + Painter); Edit Level in Blender; the asset library manifest with a Blueprint's parts.
- Blender: adopting a skeletal mesh with an animation (asset folder, `asset.json` with the Unreal paths, MDL, RIG and ANIM files, the action imported and active), pushes going back to the original Unreal path, the asset library build (catalogs, linked pipeline asset, Unreal mesh, Blueprint with parts, Cycles previews, rebuild reusing cached meshes), dragging library assets into a layout and syncing them, the background jobs.
- The Blender command port: commands with the right key are queued, a wrong key is refused, a second Blender cannot take the port.
- Painter plugin: Edit in Substance opens the `.spp` (or refuses while another project has unsaved changes), the texture push after an export runs in the background and respects the project setting.
- GM's Screen: Set up Unreal project on a test `.uproject` (plugins, `bRemoteExecution`, `GMScreen.json`; a second run changes nothing else), round-trip options in Settings, installing and uninstalling the Unreal bridge next to an existing `init_unreal.py`.
- **Not tested in a real Unreal Editor (none available here):** the menus appearing (ToolMenus names and the Python entry class), remote execution, the FBX exports and imports, reading and writing actors, lights, cameras, tags and folders, Blueprint parts, the level save, light unit conversion through Unreal's own function, and whether Unreal's exported FBX lands in Blender at the right size and orientation (it is unit-scaled and transform-applied on import, but this needs a real export to confirm). Also untested: Painter 12.2 itself, the Blender port and Blender UI dialogs in a real Blender window, Blender launching from Unreal, and bringing Blender's window to the front.

**1.3.0 (environment tasks), tested on Linux with Blender 5.3.0's Python module and PySide6 6.12 offscreen (checked from screenshots):**
- New environments get the five tasks (assigned to you if ticked) and the Blockout folder. An environment.json from 1.2 (only `"layout"`, Layout v001 and v002 on disk) shows Layout In Review with v002, gets the `tasks` block at the next status change with Layout unchanged, and a later `"layout"` write by an older add-on wins when it is newer.
- Background Blender builds `Forest_Blockout_v001.blend` (Ref with the scale proxy, Blockout collection, metric, ACES 1.3), then `Forest_Layout_v001.blend` with `Library_Instances`, `Unique_Instances` and the Blockout collection linked from `//../Blockout/Forest_Blockout_v001.blend` as a wireframe, unselectable guide.
- Game Art Setup 1.2 in Blender: New Environment (Blockout v001 from the open scene), New Layout from the panel, Open of the other task, Version Up of the Blockout (v002 recorded), Update Blockout Guide (the library now points at v002), statuses of the Unreal tasks, and the panel's rows.
- Environments page: five task columns and pills (two rows on cards), filters and bulk menus with task names, the detail rows with the level path, the dashboard lists, the New Environment dialog. Every earlier test (VFX and game pages, the 1.2.1 slow-drive checks) still passes.
- Unreal: the script that runs inside Unreal, against a stand-in `unreal` module (existing level, already open, unsaved changes saved or cancelled, each template, the command-line variant), and the open flow with a stand-in editor and command-line tool (create, then start the editor at the level; level exists; editor open; editor open but unreachable). **Not tested in a real Unreal Editor:** the template paths, `-run=pythonscript`, the map argument on the command line, and remote execution.

**1.2.1 (background reading), tested on Linux with a simulated slow drive** (every folder listing 10 ms, every file stat 2 ms, every file open 20 ms; a project of 150 shots with 300 effects, `.blend` work files with previews, 300-frame `Output` folders and ref movies):
- Longest time the window stopped responding: opening the project 0.17 s (1.2.0: 61 s), changing a status 0.29 s including the write (1.2.0: 62 s), the 3 s live check 0.01 s (1.2.0: 4.9 s), a full re-read 0.03 s (1.2.0: 62 s), browsing shots 0.14 s (1.2.0: 1.1 s).
- The project was fully read in 6.7 s; the first shots showed after 1.2 s.
- The background read finds exactly the same shots, effects, tasks, statuses, versions and assets as 1.2.0 on the VFX, game and VFX-asset test projects, and its change check matches the full read. A read that finishes after a write is discarded and redone; a project switch cancels the read in progress.
- Game projects: every page, a status change and the Dev Tracker, as in 1.1.
- Not tested on a real Google Drive (Drive for desktop does not run on Linux).

**1.2.0 (VFX), tested on Linux with Blender 5.3.0's Python module, PySide6 6.12 offscreen (checked from screenshots) and PyAV 19.0.2:**
- Shots page, shot and effect detail, VFX assets page, dashboard, and the new-shot, project-type and new-asset dialogs, on a test project shaped like Shots_Work (existing shots without json, a shot with effect.json and an overdue due date, an empty shot).
- Picking up existing shots and effects, task status from files, rollups with Delivered, writes to `shot.json` / `effect.json`, casting assets and "used in", creating shots and effects.
- Frame range and fps read from `.nk` and `.ma` track files; ref movie frame rate, length, size and a thumbnail frame.
- In real Blender 5.3 (as a Python module): the Shot Setup add-on's confirm step, background copy and tracking import, and GM's Screen's background job that builds a shot's v001 from the startup scene. Camera tracks in `.abc`, `.fbx` and `.usd` (23.976 fps, frames 1001-1096) land on the same frames and positions as the source, with the ref movie as camera background.
- Installing both add-ons into a Blender 5.3 user folder that had Shot Setup 1.0 enabled: the old file is renamed, both add-ons are enabled, `shot_setup` then loads 1.1.0; uninstall removes both.

**From 1.1, tested the same way:** game assets and environments, building the MDL and Layout `.blend` through Game Art Setup, statuses, assignees, notes, activity, issues, versions, `.blend` thumbnails, every page, and the UE import script compiling.

**Installer, tested under Wine 9 (Windows emulation on Linux):**
- 1.2.0: silent update over an installed 1.1.0, with Shot Setup 1.0 in Blender 5.3's add-ons folder: the old file becomes `shot_setup.py.bak`, both add-ons are copied (1.1.3 and 1.1.0) and the enable call names both. The bundled PyAV/FFmpeg reads the test ref movies (frame rate, length, size, a frame). The VFX pages run on the installed Python and Qt with ref thumbnails (offscreen display, so without fonts). Settings > Integrations status rows. Uninstall removes the app, both add-ons and the Painter plugin, and keeps the `.bak` and your settings.
- 1.1.0: install, update in place, uninstall, shortcuts, the Apps & Features entry, `GMScreen.exe` starting the bundled Python and Qt, the Blender step against a stand-in `blender.exe` 5.3, and the Painter plugin copy.

**Not tested (needs your Windows machine):**
- The installer on real Windows 10/11: SmartScreen, the "GM's Screen is running" check (Wine does not lock running files), and Qt's normal Windows display (Wine lacks two Windows APIs Qt uses, so it ran with Qt's offscreen display).
- Enabling the add-ons in a real Blender 5.3 on Windows (`blender -b` + `save_userpref`).
- Launching Blender, Painter, Designer, Nuke and Unreal. Opening the generated `.nk` in Nuke.
- Plastic `cm checkout`.
- Everything inside Unreal: remote execution, FBX import, renames, the master material and instances.
- Native dialogs and drag-and-drop on Windows.

## Changelog
- **1.6.0:** Quality-of-life pass. New Game folder layout (Assets, Ref, Publish, `.pipeline/BlenderAssetLibrary.blend`, personal exports in `.local`), one work file per task (Plastic keeps history), editable per project (Settings > Folder Layout, moves through Plastic), Upgrade project for old projects only. Open uses the running Blender; creating files runs as background jobs with a job tray. Clicking never opens tasks; deselecting clears the detail panel; tree rows start collapsed; narrow panels no longer cut text. Status key and tooltips on every control. Versions tab = Plastic history with Roll back. Delete assets/environments. Check in per task, automatic tracker check-in, incoming badge, publish notices. Setup check. Remembered window layout, readable clickable Activity, "since you were last here". Show in GM's Screen from Unreal and Blender. Game Art Setup 1.5.0, Shot Setup 1.2.0, Unreal bridge 1.1.0, `pipeline_core` CORE_VERSION 4.
- **1.5.0:** Automatic publishing for Game projects. A Plastic check-in of a work file publishes it to
  `<asset>/Publish/<TASK>/` in the background (export, validation, one live version), reimports the shared Unreal assets
  from it and checks everything in. Unreal, the Blender asset library and layouts read publishes. Opening a work file
  takes the Plastic lock; others get a read-only copy. Saves stay live in your own Unreal and layouts only; undoing them
  restores the publish. Task rows show the publish state ("Waiting on <name>" when someone holds an Unreal asset). Settings
  > Project > Publishing installs the check-in trigger. Game Art Setup 1.4.0, Painter plugin 1.3.0. VFX unchanged.
- **1.4.1:** Layout sync fixes. Positions now follow Blender's Scene > Units > Unit Scale (they were off by that factor when it was not 1.0). UE5 static meshes (assets and layout meshes) are exported with centimetres baked into the FBX ("All Local"), so their size is right whether Unreal's importer applies the FBX unit scale or not; skeletal meshes keep "FBX All". After every level sync Unreal checks each mesh actor's world bounds against Blender's; anything that does not line up is listed with a likely cause, and the details go to `<Env>/.pipeline/level_sync_report.json`. Game Art Setup 1.3.1. macOS build (see Install (macOS)).
- **1.4.0:** Round trip between Unreal, Blender and Substance Painter. Unreal gets Edit in Blender, Edit Rig in Blender, Edit in Substance, Edit Level in Blender and Sync Blender Asset Library menus (per-user bridge in `Documents\UnrealEngine\Python`). Assets that are not in the pipeline are copied into the library on first edit, and pushes go back to their original Unreal path. Blender: Push to UE5 (and Push on Save) from MDL, RIG and ANIM files; Sync Level with UE5, a two-way level sync with a review list and conflict handling; a project asset library that mirrors the Content Browser. Painter pushes textures to Unreal after each save. Settings > Project: Set up Unreal project, round-trip options. Imports into Unreal now use the classic FBX importer whatever the project uses, tag the assets they write, and keep material instance settings made in Unreal. Game Art Setup 1.3.0, Painter plugin 1.2.0, Unreal bridge 1.0.0.
- **1.3.0:** Environments get five tasks: Blockout and Layout (Blender work files) and Set Dressing, Lighting and Polish (in Unreal). New environments start with the Blockout file; a new Layout file links the latest Blockout as a wireframe guide. The Unreal tasks open the environment's level (`/Game/<Project>/Maps/<Env>`, or a level you pick) in the open editor or a new one, and create it first from Unreal's Basic, Open World or empty templates when it does not exist. Environments from 1.2 keep their Layout task and status. New Environment can assign all tasks to you. Game Art Setup 1.2.0 (environment tasks in the Pipeline panel, New Layout, Update Blockout Guide), Shot Setup 1.1.1 (shared rules update only), `pipeline_core` CORE_VERSION 3.
- **1.2.1:** fixes the window freezing ("not responding") when a project is on Google Drive or another slow folder. 1.2.0 read the whole project, the thumbnails and the 3 s change check on the window's own thread, so every file access on a slow drive added up to a frozen window (about a minute on a large shot folder, after every change). Now the project is read on background threads (8 folders at a time, one listing per folder, json only when it changed), the first read fills the pages as it goes, thumbnails load in the background with a disk cache, and the live check slows down on large or slow folders. A freeze of 10 s or more writes the stack of every thread to the log, and crashes write their stack too. Detail panels no longer rebuild (and lose what you were typing) when the data did not change. The `.blend` preview reader stops at the first block after the preview, so a file saved without a preview is not read to the end. The Source and item checks in New Shot / Effect wait until you stop typing.
- **1.2.0:** VFX projects. The project type (Game or VFX) is chosen when the project is created. VFX projects have Dashboard, Shots, Assets and Activity pages: shots, effects and their tasks (Tracking, Assets, Anim, FX, Lighting in Blender; Comp in Nuke) with the Delivered status, due dates, sequences, frame ranges, ref movie thumbnails and per-task thumbnails, and a shared asset library by type with a breakdown of which effects use each asset. New Shot / Effect in the app runs the shot pipeline (folders, json, source copy, v001 from your startup scene with the track imported). The Shot Setup add-on is now a folder add-on (1.1.0) built on the shared `pipeline_core`, and the installer installs it with Game Art Setup (1.1.3). FBX tracks keep their frame numbers (Blender's FBX importer puts animation one frame late by default, and its older Python version also stretches 23.976 fps timing). Settings: Nuke path and arguments. The installer bundles PyAV for reading movies. Live refresh slows down (10 s or 30 s) when a scan of a large shot folder is slow.
- **1.1.0:** Windows installer (own Python/Qt runtime, per-user, Start Menu/desktop shortcuts, uninstaller, in-place updates, optional Blender add-on and Painter plugin). Settings > Integrations tab. App icon. Errors are shown in a dialog and written to `%LOCALAPPDATA%\GMScreen\logs\gmscreen.log`. Blender jobs fall back to the bundled add-on when Blender doesn't have it installed. Blender/app detection sorts versions numerically (5.10 after 5.9). `build_exe.bat` (PyInstaller) is replaced by the installer build.
- **1.0.0:** first version.
