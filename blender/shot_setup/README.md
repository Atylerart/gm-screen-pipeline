# Shot Setup (Blender 5.3 add-on) v1.2.0

Creates a VFX shot and effect folder from a source folder, saves the open scene as the first task file, copies the
source media into the shot, and imports the tracking camera with the reference movie as its background.

It writes the same `shot.json` and `effect.json` files that GM's Screen (VFX projects) reads, so a shot made here
shows up in GM's Screen's Shots page, and a shot made in GM's Screen can be worked on here.

## Install

The GM's Screen installer installs and updates it (Settings > Integrations in GM's Screen does the same).
By hand: Edit > Preferences > Add-ons > Install from Disk > `shot_setup.zip`, then enable "Shot Setup".
The add-on is a folder (`shot_setup/__init__.py` + `pipeline_core.py`). It replaces the single-file
`shot_setup.py` of v1.0; the GM's Screen installer renames an old `shot_setup.py` to `shot_setup.py.bak`
so Blender doesn't load both.

## Use

View3D > Sidebar > Pipeline > **New Shot / Effect**

1. If a saved scene is open: **Open Fresh Blender** (starts a second Blender with your startup scene) or
   **Continue With Current Scene**.
2. Shots root = the root of the active Blender project. With no active project, the last root is reused;
   otherwise choose an existing project folder or create a new one.
3. Pick the source folder. The shot code (3-5 letters + 3-5 digits, e.g. ELOT0229) is read from its path.
4. Effect name + task (Tracking, Assets, Anim, FX, Lighting). An existing effect folder is an error.
5. Review: tick the source items to copy, "Overwrite existing?", and see every folder and file that will be made.
   Nothing is written before OK.
6. On OK: shot folder (new or reused) + effect folder + json files, the open scene saved as
   `<Effect>/CG/<Task>/<SHOT>_<Effect>_<Task>_v001.blend`, then the copy to `<Shot>/Source` runs in the
   background (Esc cancels).
7. If `<Shot>/Source` has a `<SHOT>_<plate>_track_vNN` folder: pick a file to import or Skip. The newest
   version per plate is listed, top-level importable files only (.abc, .fbx, .usd/.usda/.usdc, .obj).

Tracking import: the scene frame rate is set from the ref movie (`<SHOT>_<plate>_ref_HD_vNN.mp4`, 23.976 ->
24/1.001), objects go into a "Tracking" collection, the camera becomes the scene camera, the frame range comes
from the file, the ref movie becomes the camera background, and the file is saved.

## Folder layout

```
<root>/<SHOT>/
    shot.json                     description, due date, source path, optional frame range / fps
    Source/                       copied source media (plates, track folders, ref movies)
    [EffectName]/                 template placeholder, kept for manual work
    <Effect>/
        effect.json               task statuses, assignees, files, cast assets
        CG/Tracking|Assets|Anim|FX|Lighting/<SHOT>_<Effect>_<Task>_v001.blend   (+ Output/)
        Comp/<SHOT>_<Effect>_Comp_v001.nk   (+ Output/; Comp is opened in Nuke from GM's Screen)
        Delivery/MultimangoSubmisionPrompt.txt
```

The structure is built in code; the `00_[ClipName]_Template` folder is never read or written.

## Shared rules

`pipeline_core.py` is a copy of GM's Screen's `gmscreen/core/pipeline_core.py` (CORE_VERSION 2). Shot code,
folders, file names, task list, statuses, tracking and ref file names, and the json files all come from it.
Game Art Setup ships the same copy. Keep all three identical; the GM's Screen installer build checks it.

GM's Screen also uses `import_tracking_file()` from this add-on: when GM's Screen creates the first .blend of a
shot, it runs Blender in the background, keeps your startup scene as it is, imports the tracking the same way,
and saves.

## Changelog

- **1.2.0** (GM's Screen 1.6.0): the panel is hidden in Game projects (Game Art Setup handles those); every
  property has a tooltip; ships `pipeline_core` CORE_VERSION 4 (Game folder layout file). Nothing changes for shots.
- **1.1.1** (GM's Screen 1.3.0): ships the shared `pipeline_core` CORE_VERSION 3 (environment tasks for
  game projects). Nothing changes for shots.
- **1.1.0** (GM's Screen 1.2.0): folder add-on built on the shared `pipeline_core`; writes `shot.json` and
  `effect.json` (the saved task is set to In Progress with its file); task buttons in pipeline order (Tracking,
  Assets, Anim, FX, Lighting); scene frame rate from the ref movie; FBX tracks keep their frame numbers (Animation
  Offset 0, and Blender's newer C++ FBX importer, which keeps 23.976 fps timing exact; the older Python importer
  stretched it by 1.001); `import_tracking_file()` reusable by GM's Screen; installed by the GM's Screen
  installer.
- **1.0.0**: single file `shot_setup.py`; tested by Austin.

## Test status

- Tested in Blender 5.3.0 (its Python module, on Linux) with a camera track made in Blender (23.976 fps, frames
  1001-1096) and a matching ref movie: the confirm step (folders, `shot.json`, `effect.json`, the saved .blend),
  the background copy, and the tracking import of `.abc`, `.fbx` and `.usd`. All three give frames 1001-1096,
  23.976 fps from the ref movie, the camera in "Tracking" as the scene camera, the ref movie as its background,
  and the same camera position as the source on the last frame. Also tested: GM's Screen building a shot's
  first .blend with this add-on in background Blender, and the GM's Screen installer replacing 1.0 with 1.1.0.
- Not tested: the dialogs themselves (Blender as a Python module has no windows; they are unchanged from 1.0.0),
  and tracks exported by your tracking software. FBX now imports with Animation Offset 0, so a key on frame 1001
  in the file lands on frame 1001 (Blender's default puts it on 1002).
