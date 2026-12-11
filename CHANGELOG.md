# Changelog

Releases follow the GM's Screen version (`APP_VERSION` in `gm_screen/gmscreen/core/constants.py`). Each entry lists the
component versions it ships. Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Versions:
[Semantic Versioning](https://semver.org/) (MAJOR.MINOR.PATCH).

Details for each release are in `gm_screen/README.md` (Changelog section) and the add-on READMEs.

## [Unreleased]
### Added
- GitHub repository, CI (tests, Windows installer, macOS app) and release workflow.
- `docs/WALKTHROUGH.md`: what each file does, how the apps talk to each other, a Push to UE5 trace.
- `tests/`: shared-module sync, compile check, version check, naming rules, transform round trip.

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
