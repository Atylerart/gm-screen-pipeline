---
name: gm-screen
description: Context for GM's Screen, Austin's game-art pipeline and tracker (Blender, Substance 3D Painter, Unreal Engine 5). Use whenever a chat mentions GM's Screen, its assets, environments, tasks, publishing, the Dev Tracker, or the gmscreen tools.
---

# GM's Screen

GM's Screen is Austin's desktop app for game production. It is the hub of a game-art pipeline that connects Blender 5.3+, Substance 3D Painter and Unreal Engine 5 (Austin's PC runs UE 5.8). It also tracks work: Dashboard, Assets, Environments, Dev Tracker, Activity, users and notes.

Code lives in the private GitHub repo `Atylerart/gm-screen-pipeline`. Austin's dev branch is `claude/project-thread-iqmmif`, and he tests from it with `tools\dev\dev_update.bat` on Windows. Project content (.blend, .spp, .uasset, textures) is shared through Plastic SCM, which Austin uses directly. GM's Screen has no version-control features.

Parts of the system:
- `src/gms_core`: shared rules (folders, tasks, publishing, Unreal paths, level sync), copied into every app at build time.
- `src/gmscreen`: the GM's Screen app (PySide6). `gm_screen.py --mcp` runs its MCP server, which gives Claude the `gmscreen` tools.
- `src/blender_addon/game_art_setup`: the Game Art Setup add-on for Blender.
- `src/painter_plugin`: the Painter plugin (bake setup, export on save, Publish Textures).
- `src/unreal_bridge`: Unreal Editor menus (Edit in Blender / Substance, Edit Level in Blender).

## Project folder (the art folder; Unreal mirrors it path for path)

```
<Project>/
  Characters/<Asset>/          <Asset>.blend, <Asset>_Rig.blend, <Asset>_Sculpt.blend, <Asset>_Tex.blend,
                               <Asset>.spp, Animations/<Asset>_Anim.blend, Ref/, Export/
  Props/<Category>/<Asset>/    same files (Weapon, Vehicle, Prop, Foliage, Rock, Architecture, ModularKit, ...)
  Materials/<Asset>/           material, decal and trim-sheet assets
  Environments/<Env>/          <Env>_<Step>.blend per step, Ref/, Export/, and the env's own assets as subfolders
  Ref/  Documents/  Story/     project-wide material
  .gmscreen/                   tracker data: project.json, layout.json, users, notes/, issues/, activity/
  .local/                      per-person scratch, never shared (Painter exports, bake meshes, Deleted/)
```

Folder names can be changed per project (Settings > Folder Layout). Never hard-code them; the layout decides.

In Unreal, the content root is `/Game/<Project>`:
- An asset's folder is the content root plus its path on disk, for example `/Game/Elixir/Props/Prop/Crate/SM_Crate`.
- Levels are at `<content root>/Maps/<Env>/L_<Env>`, with one sublevel per step: `L_<Env>_Blockout`, `L_<Env>_Layout`, and so on.
- Starter folders: Maps, Blueprints, Core, UI, Audio, VFX, Animations, Data.
- Store and sample packs stay outside the content root.

## Naming (UE style guide; applies to new items)

- Static meshes `SM_<Asset>`, skeletal meshes `SK_<Asset>`, high poly `SM_<Asset>_high`, collision `UCX_SM_<Asset>_00`.
- Blender materials `M_<Asset>[_<Part>]`. In Unreal these become `MI_<Asset>` instances of the master material `M_Master_Standard`.
- Textures `T_<Set>_<Map>` with maps BC, N, ORM, E. 2D / UI assets: `T_<Asset>_<image file name>`.
- Armature root bone `root`, actions `AS_<Name>`, levels `L_`.
- Item names use letters, digits and `_`, start with a letter, and have no category prefix. Examples: `WoodenCrate`, `Harbor`.
- Materials must be named after the asset and assigned. Painter's `DefaultMaterial` is never acceptable.

## Tasks and statuses

Asset tasks, in order (the category decides which an asset has):

| Task | Name | Where the work happens |
|---|---|---|
| CONCEPT | Concept | paintings (`<Name>_Concept.psd`, `_02`, …) in Photoshop or Moko, or `<Name>_Concept.blend` in Blender |
| SCULPT | Sculpting | `<A>_Sculpt.blend` (characters and hero assets) |
| MDL | Modeling | `<A>.blend`, with Blockout / High / Low / Collision collections; model only |
| TEX | Texturing | `<A>_Tex.blend` links the model read-only and holds the materials; Painter is opened from it |
| RIG | Rigging | `<A>_Rig.blend`; never in the model file |
| ANIM | Animation | `Animations/<A>_Anim.blend`, links the rig |
| IMAGES | Images | the `Images/` folder of a 2D / UI asset (its only task) |
| IMPLEMENT | Implementation | in Unreal |

Environment tasks: CONCEPT (paintings or a Concept .blend, like assets; no sublevel), then BLOCKOUT, LAYOUT, DRESSING (Set Dressing), LIGHTING, POLISH.
- Each step after Concept has its own `<Env>_<Step>.blend` and a matching Unreal sublevel.
- Each Blender file and its sublevel sync both ways (Sync Level).
- Earlier steps show read-only in later step files as `GUIDE_<Step>`.
- New Unreal levels start empty.

Statuses (ShotGrid style): not_started, ready, wip (In Progress), review, retake, approved, on_hold, omitted. An item's status is the rollup of its tasks' statuses. Artists can go to the Previous or Next step at any time.

Dev Tracker issues have keys like `GMS-12`:
- types: bug, feature, task, chore
- statuses: backlog, todo, in_progress, in_review, done, canceled
- priorities: urgent, high, medium, low, none

## Publish

There is one Publish button per task, in GM's Screen, Blender and Painter. Publishing exports the saved work file into the item's `Export/` folder, checks it, and imports it into Unreal. If Unreal is closed, the import runs headless.

What each task publishes:
- Modeling: the mesh.
- Texturing: the mesh, its materials and every map.
- Rigging: the SK mesh.
- Animation: the animations.
- Images: every image in a 2D / UI asset's Images folder, as a texture.

Rules:
- Checking `Export/` into Plastic is what shares a publish.
- Unsaved changes in an open Blender are not included.
- An asset whose Low collection is still empty publishes its Blockout as a placeholder. The finished mesh later replaces it in place, and placements are kept.
- Publish dots: none, placeholder (blue), current (green), changed (orange, saved but not published).
- The project's Blender asset library is the project folder itself. Publish updates it, and the library entry is the textured asset. Unreal-only content (Fab packs, Blueprints) is not in it.

## Austin's standing rules

- Ask questions before assuming. Build only what he asks for; propose extras as questions. Confirm the plan before building anything big.
- Use industry-standard practice by default. Keep it simple and modular, with no giant scripts.
- Answers should be informative and plain, with no flattery.
- Code goes in through a branch and a PR. Once the work is finished and CI passes, merge it and give him the build.

## Using the gmscreen tools (when the connector is available)

All tools take an optional `project` (folder path or name). Without it, they use the project last opened in GM's Screen. Items can be given by name or key (`Props/Prop/Crate`).

- **Look around:** `list_projects`, `project_summary`, `list_items` (filters: kind, status, task_status, assignee, category, environment, search), `get_item`, `get_notes`, `list_activity`.
- **Track:** `set_task_status`, `assign_task` (`"me"` is this PC's user), `update_item` (description, tags, priority, milestone), `add_note`.
- **Static to skeletal:** `change_to_skeletal` makes a static mesh asset skeletal so it can be rigged and animated (SM_ -> SK_, Rigging and Animation tasks added, its Blender files renamed). Unreal's SM_ mesh is left as it is; the Rigging file's publish imports SK_ next to it. Ask first, and have Austin save and close the asset's Blender files.
- **Create:** `create_asset`, `create_environment`. Both build the first .blend by default.
- **Work in apps on Austin's PC:**
  - `open_task` opens Blender, Painter, Designer, Unreal or the Ref folder. A missing file is created only with `create_if_missing=true`, so ask first.
  - `open_level_in_unreal` opens an environment's level.
- **Ship:** `list_unpublished` shows what changed, then `publish` (one or many, with an optional comment). `push_to_unreal` re-imports the last publish.
- **Dev Tracker:** `list_issues`, `create_issue`, `update_issue`.
- **Long work** (publish, builds, bakes, imports) returns a job id. Check it with `job_status`.

Every change appears in Activity under Austin's user. Nothing can be deleted through the tools. If the tools are missing:
- in Claude Desktop or Claude Code on Austin's PC, run GM's Screen > Settings > Integrations > Connect to Claude, then restart Claude Desktop;
- in claude.ai on the web or phone, the local server can't be reached.

## Concept
- A Concept task (assets and environments) holds any number of layered paintings beside the item's Blender files: `<Name>_Concept.psd`, `<Name>_Concept_02.psd`, … Photoshop and Moko both open them.
- `open_task` with task CONCEPT opens a painting in the user's own Concept app (their GM's Screen setting), or the app given: `photoshop`, `moko`, `blender` (`<Name>_Concept.blend`, a 3D base to paint over, never published) or `folder` (the Ref folder). With several paintings give `painting`; `painting: new` makes a blank one.
- `publish` with task CONCEPT writes each painting's flattened image into the Ref folder as `<painting name>.png`; nothing goes to Unreal. `paintings` picks which (default: every one saved after its last publish).

## 2D / UI assets
- Category `UI`, for finished images: a card painting's layers, an icon set, widget art. One asset holds any number of images. It has one task, IMAGES, and no Blender or Painter files.
- To make one: `create_asset` with category UI (add `environment` for one environment's own), then put the images directly in the `images_folder` it returns (png, tga, jpg, bmp or tif; subfolders are not sent), then `publish` with task IMAGES. `get_item` lists each image with its Unreal texture name.
- `Props/UI/<Asset>/Images/Frame.png` becomes `<content root>/Props/UI/<Asset>/T_<Asset>_Frame`. A file name that already starts with the asset's name or `T_` is not prefixed again.
- Publishing again updates the same textures, so references keep working. Keep the file names: a renamed image makes a new texture, and the old one stays in Unreal.
- New textures get Unreal's UI settings (UserInterface2D compression, no mipmaps, UI group). Settings changed in Unreal afterwards are kept.
