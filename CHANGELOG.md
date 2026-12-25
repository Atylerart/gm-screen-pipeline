# Changelog

Releases follow the GM's Screen version (`APP_VERSION` in `src/gmscreen/__init__.py`). The Blender add-on, Painter
plugin and Unreal bridge carry the same version. Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).
Versions: [Semantic Versioning](https://semver.org/) (MAJOR.MINOR.PATCH).

## [2.0.0] - 2026-12-12
A clean rebuild for game projects only: folder structure, round trip (Blender, Substance 3D Painter, Unreal Engine 5)
and publishing, plus the tracker (Dashboard, Assets, Environments, Dev Tracker, Activity, users, notes).
Projects made with 1.x are not read: start a new project (2.0 has no upgrade or compatibility code).
### Fixed
- Publishing a model with Unreal closed kept old material slots: after M_BattleCard became M_BattleCard_Front / _Back / _Edge, SM_BattleCard kept the old slot and the Back material landed in it under the old name, while the publish reported success. Before the import, the mesh's slots are now set to the published file's materials (by name, in order; a slot whose name stays keeps its material), which needs no editor window. A mesh whose slots still don't match afterwards gets a warning in the publish result. Meshes already affected come right on their next publish.
- Moko was looked for in the wrong place: a path saved earlier that no longer exists (Moko moved from a just-for-me install to Program Files) was kept. A saved application path that is gone is now replaced by where the app is found (and saved); Moko is looked for in Program Files\\Moko first.
- Settings didn't save a changed application path (Blender, Painter, Designer, Unreal, Photoshop, Moko) or other Applications / Project setting once settings.json already had that key: only keys new to the file were written. Every edited value is saved now, and other programs' changes to the file meanwhile are still kept.
- Painter started for a new project (GM's Screen, Claude's open_task, Unreal's Edit in Substance) closed again: it was started by the background Blender that exported the meshes, and went when that Blender quit. Background Blender now only exports and writes the Painter job; GM's Screen / Unreal then start Painter themselves, detached and on Windows outside their job object.
- Skeletal material instances rendered grey in game ("missing usage flag SkeletalMesh"): a skeletal publish ticks Used with Skeletal Mesh on the master material (and saves it), and new or rebuilt masters have it from the start.
- Rigged meshes and their animations arrived in Unreal 100x too small: the skeletal and animation imports now convert the rig's metres to centimetres (convert_scene_unit). Static meshes are unchanged.
- Skeletal publish left SK_ meshes grey in Unreal: each material slot is now written back into the mesh's slot array before it is set, the mesh is saved even though Unreal doesn't mark it changed (only_if_is_dirty=False), and the log counts only slots that really hold their material instance (a warning in the publish result otherwise).
- Open in Painter on an asset with no Painter project but with textures already in its export folder (e.g. baked in
  Blender) made a new project whose first export wrote over those textures. They are now moved, unchanged, into
  `Kept_<date_time>/` first, and Painter says where.
- Task pictures (thumbnails): a file with only the scale reference no longer gets a flat, empty picture (any older
  picture of that task is removed, so the category placeholder shows). Every Publish makes the task's picture again
  (also when Blender runs in the background); empty pictures are never shown and are made again.
- Publishing with the Unreal editor closed failed with "No result from Unreal": the headless script was passed as
  a Windows short (8.3) path from Temp. It now goes in the Unreal project's `Saved/GMScreen` folder as a plain path,
  and when Unreal gives no result the error shows its last output.
### Added
- **2D / UI assets** (category 2D / UI): one asset holds any number of finished images (a card painting's layers, an icon
  set) in its `Images` folder, with one task, Images, and no Blender file. Publish imports each image into Unreal as
  `T_<Asset>_<image>` in the asset's folder; publishing again updates the same textures, so everything that uses them
  keeps working. New textures get the UI settings (UserInterface2D compression, no mipmaps, UI texture group); settings
  changed in Unreal are kept. The thumbnail is the first image, or the one you set. MCP: `create_asset` (category UI)
  returns the images folder, `get_item` lists the images with their texture names, `publish` takes task IMAGES.
- **GM's Screen for iPad** (`ipad/`, a separate app): the same project folders, tasks and statuses, for concept art in
  Procreate and Photoshop, with Publish to Ref. Projects are opened from the iPad or iCloud Drive; installed from
  Xcode (see `ipad/README.md`). No Google Drive yet.
- **Link to Google Drive** (File menu): keeps a copy of the project in a Google account, through Google Drive for
  desktop (Google's app does the sign-in; with several accounts you pick one). Drive gets the same path as the PC
  without the drive letter: `D:\Projects\Elixir` -> `My Drive/Projects/Elixir`. Every folder is made (except `.local`,
  `.git` and what Unreal regenerates), with the tracker data, task pictures and Ref files in them. It follows changes
  while GM's Screen is open, never deletes anything, and leaves files that are newer in Drive alone.
- Concept task for environments (before Blockout), like assets have.
- Concept paintings: a Concept task (assets and environments) holds any number of layered `.psd` paintings beside the item's Blender files (`<Name>_Concept.psd`, `<Name>_Concept_02.psd`, ...). Open opens one in the user's own "Concept opens in" app (Settings > Applications: Photoshop, Moko or Blender; Photoshop and Moko paths there too); with several you pick one, with none a blank white 3840 x 2160 painting is made after asking. The task's More menu has Open in Photoshop / Moko / Blender, New painting in Photoshop / Moko and Open Ref folder. Publish on Concept asks which paintings and writes each one's flattened image into the Ref folder as `<painting name>.png` (nothing goes to Unreal); the task's dot turns orange when a painting is saved after its publish, and Choose files to publish lists it. MCP: `open_task` (app photoshop / moko / blender / folder, painting), `publish` (paintings), `get_item` lists the paintings.
- Concept in Blender: `<Name>_Concept.blend`, a 3D base to paint over (Ref and Concept collections), made on first open and never published.
- Change to Skeletal Mesh (GM's Screen: right-click an asset, or the Modeling task's menu; MCP `change_to_skeletal`): a static mesh asset becomes skeletal so it can be rigged and animated. asset.json gets mesh_type skeletal, SM_<Asset> -> SK_<Asset> and the Rigging and Animation tasks; background Blender renames the model's export collection and meshes (EXPORT_SK_, SK_), links the renamed model into the Texturing file again with its materials kept, and renames the library entry. Unreal is not changed: SM_<Asset> stays, and the Rigging file's publish imports SK_<Asset> next to it. Check structure no longer offers to rename that SM_ mesh. Rigging / Animation on a static asset point to the change.
- **Opacity cards (foliage, fences, hair...)**: Blender's Texturing panel has a per-material tick box, "Painter: bake
  Opacity map from High mesh". When Painter creates the project, that texture set gets an Opacity channel, the Opacity
  baker and card ray settings (backfaces ignored, distance 0.02). Any set with an Opacity channel exports it in the
  BaseColor alpha; Blender's preview and Unreal cut it out (clip 0.33): the master material wires BaseColor alpha to
  Opacity Mask and those instances turn Masked + Two Sided. Republish keeps a material instance's hand-set parent.
- **GM's Screen for Claude** (MCP server, `src/gmscreen/mcp/`): Claude Desktop and Claude Code can work in GM's Screen
  projects from any chat: read projects, assets, environments, tasks, notes, activity and Dev Tracker issues; set
  task status, assign, edit fields, add notes; create assets and environments; open tasks in Blender / Painter /
  Designer / Unreal; list unpublished changes and publish; push a publish to Unreal again; open an environment's
  level; create and update issues. Long work runs as a background job (`job_status`). Changes are logged in Activity
  under this PC's user. **Connect to Claude** (Settings > Integrations, an installer option, `integrations install
  --claude`, and `dev_update.bat`) adds the server to Claude Desktop's and Claude Code's settings; uninstalling
  GM's Screen takes it out again.
- **gm-screen skill** (`src/gmscreen/mcp/skill/gm-screen/SKILL.md`): what GM's Screen is, the folder layout, naming,
  tasks, publish rules, Austin's standing rules and which tool to use for what. The MCP server sends it to every
  Claude chat as its instructions; Connect to Claude also installs it for Claude Code (`~/.claude/skills/gm-screen`),
  and the uninstaller removes it.
- **Choose files to publish** (Assets page, Tools menu, Ctrl+Shift+P): a list of every task file saved after its
  last publish (the orange dot) with a tick box each; OK publishes the ticked ones, Publish all every one, one after
  the other in the background, with one optional note and one notice saying what worked.
- **Task thumbnails**: every save of a task file in Blender draws a picture of it into
  `<entity>/.pipeline/thumbs/<TASK>.png`; GM's Screen shows the latest task's picture (a textured asset shows its
  Texturing file, an environment its latest step). Blank or black `.blend` previews are skipped.
  Older items whose latest task file has no picture yet get one once from a hidden background Blender (the file
  is opened, never saved); new items keep the category placeholder until their first save.
- **Publish dots per task**: a task's dot turns orange only when that task's own file was saved after its last
  publish ("Saved, not published"); moving on to Texturing no longer turns the Modeling row orange. Every dot has a
  tooltip saying what it means and when it was last published.
- **Window fits any screen**: the filter bars wrap instead of forcing the window to 2100 px, so the panel divider
  drags again and the window works down to about 900 px wide; grid cards share the row evenly.
- **Sleeker look**: new dark theme (softer borders, rounded cards and menus, combo arrows, accent hover on the panel
  divider), menu items with tooltips.
- **Material instances set up on every publish**: the master material has its own default textures
  (`Materials/Defaults/T_Default_*`, never an asset's), is rebuilt in place when its texture parameters are broken,
  and each `MI_` is checked (parent, every map); anything that can't be fixed is listed in the publish result.
- **Which Blender?**: opening a file from GM's Screen or Unreal while a Blender is already open asks whether to
  open it there or in a new Blender. A Blender started with a file now listens for GM's Screen and Unreal (it
  didn't, so every Open started another Blender and Sync / Edit in Blender couldn't reach it).
- **Open in Painter** replaces Send to Painter. An existing `<Asset>.spp` is opened exactly as it was saved: no mesh
  reload, no re-bake, never rewritten (Send to Painter reloaded the mesh and baked again, which could lose painted
  layers). Only an asset without a Painter project gets the low / high export, a new project and a bake. A new
  project is never saved over an existing file.
- **Textured assets in the Blender asset library**: once an asset has a Texturing file and its finished mesh is
  published, its library entry lives in `<Asset>_Tex.blend` (the mesh with its materials and textures) instead of
  the model file. The model file's entry is removed so the asset shows once, layouts that placed the bare model
  switch to the textured one when they open, and the pipeline's own save of the entry no longer turns the publish
  dot orange.
- **Industry names** (Allar / Epic style) for assets and environments made from now on: materials `M_<Asset>`
  (`M_<Asset>_<Part>`), Low meshes `SM_<Asset>` (`SK_` for characters; several: `SM_<Asset>_<Part>`), High meshes
  `SM_<Asset>_high`, collision `UCX_<mesh>_##` follows its mesh, the rig's armature `root`, library entries
  `SM_` / `SK_<Asset>`, trim sheets `M_<Trim>`, levels `L_<Env>` and `L_<Env>_<Step>`. Saving applies the object
  names (names already right are left alone). Unreal drops the `M_` (`MI_<Asset>`, `T_<Asset>_BC`); Painter's
  texture sets are the names without it. Older assets keep their names.
- **The project folder is the Blender asset library.** No sync button: every mesh asset is in it from the moment
  it is made (its blockout, as a placeholder), and Publish swaps in the finished mesh and a new thumbnail. Catalogs
  are the asset folders, the same as Unreal's Content Browser. Copies placed in layouts follow the publish. Content
  that only exists in Unreal (Fab packs, Blueprints) is not in the library: it has to be brought into the project.
- **Task layouts in Blender.** Opening a task's file the first time sets up its editors; the Layout task shows the
  project's Asset Browser at the bottom instead of the Timeline.
- **Texturing in Blender.** Tasks are Modeling, then Texturing (`<Asset>_Tex.blend`); Painter is part of Texturing
  (Open in Painter in the Texturing file, `<Asset>.spp`). The Texturing file links the model read-only and holds the materials; Painter's maps are
  wired into the material of the same name; Publish sends the mesh with these materials and every map they use
  (Painter's or made in Blender; ORM and a flat normal are made when missing). The rig file links the same
  materials. Modeling gets **UV Checker** (10 cm squares and 1 m blocks at the asset's texel density, never
  published) and **Load Trim Sheet** (links a Material asset's material; shared or the environment's). Trim slots
  stay linked (the Texturing file asks once) and Unreal uses the trim sheet's own `MI_<Trim>` for them.
- **Industry-standard folders.** `Characters/<Asset>`, `Props/<Category>/<Asset>`, `Materials/<Asset>`,
  `Environments/<Env>` (its own assets inside). One `<Asset>.blend` for Modeling (collections Blockout,
  High, Low, Collision), `<Asset>.spp` for Texturing, `Animations/<Asset>_Anim.blend`, and `Export/` for what Unreal
  imports. No version numbers in names: version control keeps the history.
- **Publish button** in GM's Screen (each task), Blender (GM's Screen panel) and Painter (File > GM's Screen: Publish
  Textures). It exports into the asset's `Export/` folder and imports into your Unreal; checking `Export/` in shares
  it. A publish is checked first; a failed check changes nothing and says why. Publishes show in Activity.
- **Placeholders.** While an asset's Low collection is empty, Publish sends its Blockout meshes to Unreal under the
  final name (`SM_<Asset>`). Publishing the finished mesh later replaces it in place, so every level keeps its
  placements. A warning says when the final mesh is much bigger or smaller than the placeholder.
- **Tasks by asset type, in pipeline order**: Concept (the Ref folder), Sculpting (characters,
  `<Asset>_Sculpt.blend`), Modeling, Texturing, Rigging, Animation, Implementation (opens the asset's folder in
  Unreal). Every asset and environment has a **Priority** and a **Milestone** (Info tab; table columns).
- **Previous step / Next step** in Blender (Pipeline panel) and GM's Screen (top of the Tasks tab, and each task's
  More menu): saves, then opens or makes that step's file in its app. Omitted tasks are skipped. The Blender panel
  lists every task of the asset type with a button that opens it.
- **One file and one sublevel per environment step.** Blockout, Layout, Set Dressing, Lighting and Polish each have
  `<Env>_<Step>.blend` and an Unreal sublevel `<Env>_<Step>` under the main level `<Env>`. Sync Level sends a step
  file to its own sublevel and brings that sublevel's changes back, so a step never overwrites another. A new step
  file holds one collection named after the step and shows the earlier steps as read-only `GUIDE_<Step>`
  collections (linked, so they stay current; the Blockout guide is wireframe). Every step opens in Blender or in
  Unreal (with that step's sublevel current).
- **Make Asset from Selection** (environment step files): selected blockout pieces become an asset of the
  environment (`Environments/<Env>/<Asset>`, with its own Modeling and Texturing tasks; the pieces are its Blockout,
  so Unreal gets a placeholder), and are swapped for a linked copy of it.
- **Characters keep the rig in its own file.** `<Asset>.blend` is the model only; Rigging makes `<Asset>_Rig.blend`
  with a copy of the Low mesh, and Animation links the rig from it. Before there is a rig, Publish sends the model as
  a static `SM_<Asset>` placeholder; the rig file publishes `SK_<Asset>` with its skeleton. Update Mesh from Model
  (rig file) brings model changes in, keeping the skin weights, armature and parent.
- **Status dots** in GM's Screen (grid, table, task rows) and Blender: grey never published, blue placeholder, green
  up to date, orange changed since the last publish. Compared by file content, so syncing doesn't turn them orange.
- **Unreal mirrors Explorer.** Content root `/Game/<uproject name>`; an asset's Unreal folder is the content root plus
  its folder path on disk (`/Game/Elixir/Props/Prop/Crate`). Levels are in `/Game/<Project>/Maps/<Env>/<Env>`. Set
  up Unreal project makes the UE style guide top level: Characters, Props, Materials, Environments, Maps,
  Blueprints, Core, UI, Audio, VFX, Animations, Data. Store packs stay outside the content root.
- **Set up from a folder** (welcome screen): makes a folder such as a fresh workspace a project, finds and links its
  .uproject, turns on Python and remote execution, installs the integrations, then opens Convert. Opening a project
  with no Unreal project set links the only .uproject inside it.
- **Convert existing files** (Tools): rebuilds an existing project in place. Every file and every Unreal item gets a
  row: art becomes assets and environments, Blueprints go to Core / Blueprints / UI, other files are sorted into the
  reference and documents folders, other Unreal content is sorted by type into the starter folders (sub-folders
  kept; store packs are left unless ticked). Files move (Blender links fixed), Unreal moves with its own rename
  (references kept), redirectors are cleaned up, emptied folders are removed on both sides, and a report is saved.
  Unreal asks before saving your unsaved work.
- A project made from an existing folder reuses that folder's own Ref / Documents / Story folders (e.g. `Concept`,
  `Docs`) instead of adding new ones; those folders are otherwise made when first used.
- **Convert / check structure** (Tools; Check structure is a button in the Convert window): lists every mismatch between Explorer and Unreal (misplaced assets and levels,
  Unreal folders with no art, published assets missing in Unreal, leftover redirectors, loose files) and fixes them.
  It opens by itself after a Folder Layout change so Unreal follows.
- "Use an existing level" moves that level into the environment's folder; adopting an Unreal mesh in Blender moves
  it into the new asset's folder.
### Changed
- Code split by concern: the Unreal bridge (`common`, `edit`, `actors`, `levels`, `library`), the Blender add-on
  (`steps`, `rig`, `linking`, `refcopy`, `levelsync_scene`), GM's Screen (`open_actions`, `project_actions`,
  `entity`, `tracker`) and `gms_core.convert_apply`.
- One shared package, `src/gms_core`, used by GM's Screen, the add-on, the Unreal bridge and the Painter plugin
  (copied in at build time by `tools/vendor.py`; there are no hand-kept copies any more).
- Code layout: `src/gmscreen` (app), `src/blender_addon`, `src/unreal_bridge`, `src/painter_plugin`, `installer/`.
- Deleting an asset or environment moves its folder to `.local/Deleted` in the project.
### Removed
- VFX projects, Shot Setup, Nuke.
- All version-control features (Plastic connect, check-in, team sync, history and rollback, locks, publish on
  check-in). Use your version control's own app.
- Upgrade project, the `_v###` files and every other compatibility path for 1.x projects.
- Unity and Godot export presets (Unreal Engine 5 only).
- Live update UE, per-person exports in `.local/Export`, Export Mesh / Export Animations, per-task folders
  (`MDL/`, `TEX/` ...) and `Publish/<TASK>` folders: Publish into `Export/` replaces them.

## [1.6.0] - 2026-12-11
Game Art Setup 1.5.0, Shot Setup 1.2.0, Painter plugin 1.3.0, Unreal bridge 1.1.0, pipeline_core CORE_VERSION 4.
### Added
- Per-project folder layout (`.gmscreen/layout.json`) read by every tool; Settings > Folder Layout with preview and
  validation; changing it moves the files through Plastic, fixes `.blend` links and checks in as one change.
- Upgrade project (only for projects from 1.5 and older) to the new Game layout.
- Project-wide `Ref/`, `Documents/` and `Story/` folders in Game projects (created on new and existing projects,
  renamable, Tools > Open folder).
- Background jobs with a job tray; open in the Blender that is already running.
- Status key (Help menu, button on each page) and tooltips on every control, in GM's Screen and Blender.
- Versions tab = Plastic check-in history with Roll back.
- Delete assets and environments (Plastic remove, references cleaned).
- Check in per task (GM's Screen and Blender, keeps the lock); automatic check-in of tracker data; "N new from the team"
  badge; publish result notices.
- Setup check with Fix buttons; it stays open while you fix things.
- Connect to version control from the Setup check: choose the system (Plastic for now), server and repository (or
  create one); makes the folder a workspace, adds ignore rules and does the first check-in.
- Show in GM's Screen from Unreal (asset and actor menus) and Blender.
- Remembered window size, page, splitters, filters and view per project; "Since you were last here"; Activity in plain
  sentences, clickable, with filters.
### Changed
- "Publish the checked-in version now" is gone from the task menu (publishing is automatic on check-in); a failed
  publish notice has Try again instead.
- Game layout: `Assets/<Cat>/<Asset>/{Ref,MDL,TEX,RIG,ANIM,Publish}`, `Environments/<Env>/{Ref,Blockout,Layout,Assets,Publish}`,
  `.pipeline/BlenderAssetLibrary.blend`, per-person exports in `.local`. One work file per task, no `_v###` (VFX keeps versions).
- Clicking an item only selects it; tasks open from the task rows. Deselecting clears the detail panel. Tree rows
  start collapsed.
- Blender panel: status, assignee and latest note; Open/Create for other tasks; Unreal box is a collapsed sub-panel;
  each add-on's panel only shows in its project type; Painter path comes from GM's Screen.
### Fixed
- "The handle is invalid" from Plastic commands (Install publish on check-in and others) when GM's Screen runs
  without a console: standard handles point at NUL at start, and every background command gets stdin from NUL.
- Plastic trigger name (Plastic refuses `'`), and the trigger is made on the workspace's server.
- Task labels collapsing to one letter, clipped combos and text in narrow panels, "." browse buttons, dialogs showing
  errors before any input, a stray pill in the empty detail panel; the Plastic checkout setting now says it is for VFX (Game always takes the lock).

## [1.5.0] - 2026-12-09
Game Art Setup 1.4.0, Shot Setup 1.1.1, Painter plugin 1.3.0, Unreal bridge 1.0.0, pipeline_core CORE_VERSION 3.
### Added
- Automatic publishing (Game projects): a Plastic check-in publishes the work file to `<asset>/Publish/<TASK>/`
  (one live version, `publish.json`, validation), updates the shared Unreal assets from it (open editor or
  `UnrealEditor-Cmd`) and checks it all in. Plastic after-clientcheckin trigger (`GMScreen --publish-trigger`) plus a
  catch-up while GM's Screen is open. `core/publish.py`, `core/plastic.py` (shared), `core/publisher.py`,
  `scripts/blender_publish.py`.
- Plastic locks: opening a work file in GM's Screen, Blender or Painter checks it out; others see "locked by <name>" and
  get a read-only copy.
- Live mode: saves update only your own Unreal and your own layouts; undoing in Plastic restores the publish.
- GM's Screen: publish state per task, Update Unreal from the publish, Publish the checked-in version now, Settings >
  Project > Publishing (trigger install, lock rule help).
### Changed
- Link Asset and the Blender asset library link published files instead of work files.
- Push on Save is now "Live in Unreal" and on by default; it is silent when Unreal is not open.
- VFX projects are unchanged (no publishing).

## [1.4.1] - 2026-12-09
Game Art Setup 1.3.1, Shot Setup 1.1.1, Painter plugin 1.2.0, Unreal bridge 1.0.0, pipeline_core CORE_VERSION 3.
### Fixed
- Level sync positions follow Blender's Scene > Units > Unit Scale.
- UE5 static meshes export with centimetres baked in (FBX "All Local"), so they import at the right size with either
  Unreal importer. Skeletal meshes keep "FBX All".
### Added
- After a level sync, Unreal compares every mesh actor's bounds with Blender's and reports mismatches
  (`<Env>/.pipeline/level_sync_report.json`).
- macOS build (Apple Silicon app zip) with first-run integration install.

## [1.4.0] - 2026-12-09
Game Art Setup 1.3.0, Painter plugin 1.2.0, Unreal bridge 1.0.0.
### Added
- Round trip between Unreal, Blender and Substance Painter: Edit in Blender / Edit Rig in Blender / Edit in Substance /
  Edit Level in Blender / Sync Blender Asset Library in Unreal; Push to UE5 and Push on Save in Blender; Sync Level with
  UE5 (two-way, review list, conflicts); a Blender asset library mirroring the Content Browser; Painter pushes textures
  to Unreal after each save. Settings > Project > Set up Unreal project.
### Changed
- Unreal imports always use the classic FBX importer, tag the assets they write, and keep material instance settings.

## [1.3.0]
Game Art Setup 1.2.0, Shot Setup 1.1.1, pipeline_core CORE_VERSION 3.
### Added
- Environment tasks: Blockout and Layout (Blender), Set Dressing, Lighting and Polish (Unreal). The Unreal tasks open
  or create the environment's level.

## [1.2.1]
### Fixed
- Window freezing on Google Drive and other slow folders: the project, thumbnails and live check now run on background
  threads. Freezes of 10 s or more write every thread's stack to the log.

## [1.2.0]
Game Art Setup 1.1.3, Shot Setup 1.1.0, pipeline_core CORE_VERSION 2.
### Added
- VFX projects: shots, effects and tasks (Tracking, Assets, Anim, FX, Lighting, Comp in Nuke), Delivered status, ref
  movie thumbnails, VFX asset library. Shot Setup becomes a folder add-on on the shared `pipeline_core`.

## [1.1.0]
### Added
- Windows installer with its own Python and Qt, Settings > Integrations, app icon, error log.

## [1.0.0]
- First version.
